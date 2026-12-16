"""Order HTTP API. Authentication and full cancellation are not implemented."""
import os
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from pydantic import BaseModel, Field

from app.adapters.postgres_orders import PostgresOrderRepository
from app.application.orders import IdempotencyConflict, OrderRepository, OrderNotFound, InvalidOrderTransition
from app.domain.order import OrderStatus
from app.security import Principal, current_user, require_internal

app = FastAPI(
    title="EventHub Order Service",
    version="0.2.0",
    description="Development API. Booking runs asynchronously; authentication is not yet implemented.",
)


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
