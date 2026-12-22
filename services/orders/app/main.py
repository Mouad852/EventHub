"""Order HTTP API. Authentication and full cancellation are not implemented."""
import os
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from pydantic import BaseModel, Field
import psycopg
from psycopg.rows import dict_row

from app.adapters.postgres_orders import PostgresOrderRepository
from app.application.orders import IdempotencyConflict, OrderRepository, OrderNotFound, InvalidOrderTransition
from app.domain.order import OrderStatus
from app.security import Principal, current_user, require_internal, require_metrics_access
from app.observability import indicators, prometheus
from app.tracing import configure
from app.operations import SagaOperations, SagaNotFound, SagaNotRetryable

app = FastAPI(
    title="EventHub Order Service",
    version="0.2.0",
    description="Development API. Booking runs asynchronously and requires an authenticated session.",
)
configure("eventhub-orders", app)


def get_repository() -> OrderRepository:
    database_url = os.environ.get("ORDERS_DATABASE_URL")
    if not database_url:
        raise HTTPException(status_code=503, detail="Order database is not configured")
    return PostgresOrderRepository(database_url)


class CreateOrderRequest(BaseModel):
    model_config = {"extra": "forbid"}
    event_id: UUID
    ticket_type_id: UUID
    quantity: int = Field(gt=0, strict=True)


class OrderResponse(BaseModel):
    order_id: UUID
    attendee_id: UUID
    event_id: UUID
    ticket_type_id: UUID
    quantity: int
    status: OrderStatus


@app.get("/health/live", tags=["health"])
def liveness() -> dict[str, str]:
    return {"status": "alive"}


def sli_report():
    database_url = os.getenv("ORDERS_DATABASE_URL")
    if not database_url:
        raise HTTPException(503, "Order database is not configured")
    try:
        return indicators(database_url)
    except psycopg.Error as exc:
        raise HTTPException(503, "Order database unavailable") from exc


def saga_operations():
    url = os.getenv("ORDERS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Order database is not configured")
    return SagaOperations(url)


def require_administrator(user: Annotated[Principal, Depends(current_user)]) -> Principal:
    if user.role != "administrator":
        raise HTTPException(403, "Administrator role required")
    return user


@app.get("/admin/sagas", tags=["operations"])
def list_retrying_sagas(admin: Annotated[Principal, Depends(require_administrator)], ops: Annotated[SagaOperations, Depends(saga_operations)], min_attempts: int = 5, limit: int = 50, offset: int = 0):
    if not 1 <= min_attempts <= 1000 or not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(422, "Invalid filter or pagination")
    return ops.list_retrying(min_attempts, limit, offset)


@app.post("/admin/sagas/{order_id}/retry", tags=["operations"])
def retry_saga(order_id: UUID, admin: Annotated[Principal, Depends(require_administrator)], ops: Annotated[SagaOperations, Depends(saga_operations)]):
    try:
        return ops.request_retry(order_id, admin.user_id)
    except SagaNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except SagaNotRetryable as exc:
        raise HTTPException(409, str(exc)) from exc
    except psycopg.errors.LockNotAvailable as exc:
        raise HTTPException(409, "Saga is currently being processed; try again") from exc


@app.get("/admin/sagas/{order_id}/retry-history", tags=["operations"])
def retry_history(order_id: UUID, admin: Annotated[Principal, Depends(require_administrator)], ops: Annotated[SagaOperations, Depends(saga_operations)], limit: int = 50, offset: int = 0):
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(422, "Invalid pagination")
    return ops.retry_history(order_id, limit, offset)


@app.get("/admin/slos", tags=["observability"])
def slos(user: Annotated[Principal, Depends(current_user)]):
    if user.role != "administrator":
        raise HTTPException(403, "Administrator role required")
    return sli_report()


@app.get("/internal/metrics", tags=["observability"], dependencies=[Depends(require_metrics_access)])
def metrics():
    return Response(prometheus(sli_report()), media_type="text/plain; version=0.0.4")


@app.post("/orders", response_model=OrderResponse, status_code=status.HTTP_201_CREATED, tags=["orders"])
def create_order(
    body: CreateOrderRequest,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[\x21-\x7e]+$")],
    repository: Annotated[OrderRepository, Depends(get_repository)],
    user: Annotated[Principal, Depends(current_user)],
):
    if user.role != "attendee":
        raise HTTPException(403, "Attendee role required")
    try:
        order, created = repository.create_once(
            user.user_id, body.event_id, body.ticket_type_id, body.quantity, idempotency_key,
        )
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    response.headers["Location"] = f"/orders/{order.order_id}"
    return order


@app.get("/orders", response_model=list[OrderResponse], tags=["orders"])
def list_orders(repository: Annotated[OrderRepository, Depends(get_repository)], user: Annotated[Principal, Depends(current_user)], limit: int = 50, offset: int = 0):
    if user.role != "attendee":
        raise HTTPException(403, "Attendee role required")
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(422, "Invalid pagination")
    return repository.list_for_attendee(user.user_id, limit, offset)


@app.get("/orders/{order_id}", response_model=OrderResponse, tags=["orders"])
def get_order(order_id: UUID, repository: Annotated[OrderRepository, Depends(get_repository)], user: Annotated[Principal, Depends(current_user)]):
    order = repository.get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if user.user_id != order.attendee_id and user.role != "administrator":
        raise HTTPException(status_code=403, detail="Access denied")
    return order


@app.post("/orders/{order_id}/cancel", response_model=OrderResponse, status_code=202, tags=["orders"])
def cancel_order(order_id: UUID, repository: Annotated[OrderRepository, Depends(get_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        order = repository.get(order_id)
        if order is None:
            raise OrderNotFound("Order not found")
        if user.user_id != order.attendee_id and user.role != "administrator":
            raise HTTPException(403, "Access denied")
        return repository.request_cancellation(order_id)
    except OrderNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except InvalidOrderTransition as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/internal/events/{event_id}/orders/{order_id}/cancel", response_model=OrderResponse, status_code=202, tags=["internal"], dependencies=[Depends(require_internal)])
def cancel_for_event(event_id: UUID, order_id: UUID, repository: Annotated[OrderRepository, Depends(get_repository)]):
    try:
        return repository.request_event_cancellation(event_id, order_id)
    except OrderNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except InvalidOrderTransition as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/internal/orders/{order_id}", response_model=OrderResponse, tags=["internal"], dependencies=[Depends(require_internal)])
def internal_order(order_id: UUID, repository: Annotated[OrderRepository, Depends(get_repository)]):
    order = repository.get(order_id)
    if order is None:
        raise HTTPException(404, "Order not found")
    return order


@app.get("/internal/projection/events", dependencies=[Depends(require_internal)], tags=["internal"])
def export_projection_events():
    url = os.getenv("ORDERS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Order database is not configured")
    with psycopg.connect(url, row_factory=dict_row) as conn:
        rows = conn.execute("SELECT event_id,order_id,revision,event_type,schema_version,payload FROM order_outbox ORDER BY order_id,revision").fetchall()
    return [{"event_id": str(row["event_id"]), "source":"orders", "entity_id":str(row["order_id"]),
             "revision":row["revision"], "event_type":row["event_type"], "schema_version":row["schema_version"], "payload":row["payload"]} for row in rows]
