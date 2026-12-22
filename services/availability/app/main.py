"""Availability development API. Authentication and organizer authorization are pending."""
import os
from typing import Annotated
from uuid import UUID
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, Field
import psycopg
from psycopg.rows import dict_row

from app.adapters.postgres_availability import PostgresAvailability
from app.application import events as event_use_cases
from app.application import paid_holds, reservations
from app.adapters.payment_verifier import HttpPaymentVerifier, PaymentVerificationUnavailable
from app.adapters.postgres_events import PostgresEvents
from app.domain.availability import CapacityUnavailable, Conflict, NotFound
from app.domain.events import EventConflict, EventNotFound
from app.security import Principal, current_user, require_internal
from app.tracing import configure
from app.application.event_access import (
    EventAccessDenied,
    authorize_event_manager,
    authorize_moderation,
    authorize_organizer,
)

app = FastAPI(title="EventHub Availability", version="0.1.0", description="Development API with role and ownership checks.")
configure("eventhub-availability", app)

@app.exception_handler(EventAccessDenied)
def event_access_denied_handler(_request, exc):
    return JSONResponse(
        status_code=403,
        content={"detail": str(exc)},
    )

@app.exception_handler(event_use_cases.InvalidEventQuery)
def invalid_event_query_handler(_request, exc):
    return JSONResponse(
        status_code=422,
        content={"detail": str(exc)},
    )

def get_repository() -> PostgresAvailability:
    url = os.environ.get("AVAILABILITY_DATABASE_URL")
    if not url:
        raise HTTPException(status_code=503, detail="Availability database is not configured")
    return PostgresAvailability(url)


def get_event_repository() -> PostgresEvents:
    url = os.environ.get("AVAILABILITY_DATABASE_URL")
    if not url:
        raise HTTPException(status_code=503, detail="Event database is not configured")
    return PostgresEvents(url)


class HoldRequest(BaseModel):
    order_id: UUID
    event_id: UUID | None = None
    ticket_type_id: UUID
    quantity: int = Field(gt=0, strict=True)


class EventDetails(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    venue: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=100)
    starts_at: AwareDatetime


class CreateEvent(EventDetails):
    model_config = {"extra": "forbid"}


class TicketTypeDetails(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    capacity: int = Field(gt=0, strict=True)
    price_minor: int = Field(gt=0, strict=True)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class CommitRequest(BaseModel):
    charge_id: UUID


class RefundRequest(BaseModel):
    refund_id: UUID


def get_payment_verifier() -> HttpPaymentVerifier:
    url = os.environ.get("PAYMENT_PROVIDER_URL")
    if not url:
        raise HTTPException(503, "Payment provider is not configured")
    return HttpPaymentVerifier(url)


def require_organizer(user: Principal) -> None:
    try:
        authorize_organizer(user.role)
    except EventAccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.post("/events", status_code=201, tags=["events"])
def create_event(body: CreateEvent, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    return event_use_cases.create(repo, user, body.model_dump())


def require_event_manager(repo: PostgresEvents, event_id: UUID, user: Principal):
    event = repo.get(event_id)

    try:
        authorize_event_manager(user.user_id, user.role, event.organizer_id)
    except EventAccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc

    return event


@app.get("/events", tags=["events"])
def search_events(repo: Annotated[PostgresEvents, Depends(get_event_repository)], keyword: str | None = None,
                  city: str | None = None, category: str | None = None, date_from: AwareDatetime | None = None,
                  date_to: AwareDatetime | None = None, limit: int = 50, offset: int = 0):
    return event_use_cases.search(
        repo,
        keyword,
        city,
        category,
        date_from,
        date_to,
        limit,
        offset,
    )


@app.get("/my/events", tags=["events"])
def my_events(repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)], limit: int = 50, offset: int = 0):
    return event_use_cases.list_organizer_events(
        repo,
        user,
        limit,
        offset,
    )


@app.get("/admin/events", tags=["events"])
def admin_events(repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)], status: Literal["DRAFT","PENDING","PUBLISHED","SUSPENDED","REMOVED","CANCELLED"] | None = None, limit: int = 50, offset: int = 0):
    return event_use_cases.list_admin_events(
        repo,
        user,
        status,
        limit,
        offset,
    )


@app.get("/events/{event_id}", tags=["events"])
def get_event(event_id: UUID, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        return event_use_cases.get_visible(repo, event_id, user)
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/events/{event_id}", tags=["events"])
def update_event(event_id: UUID, body: EventDetails, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        return event_use_cases.update(
            repo,
            event_id,
            user,
            body.model_dump(),
        )
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/events/{event_id}/transitions/{action}", tags=["events"])
def transition_event(event_id: UUID, action: Literal["submit", "approve", "suspend", "remove", "cancel"], repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        return event_use_cases.transition(
            repo,
            event_id,
            action,
            user,
        )
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/events/{event_id}/ticket-types", status_code=201, tags=["events"])
def add_ticket_type(event_id: UUID, body: TicketTypeDetails, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        return event_use_cases.add_ticket_type(
            repo,
            event_id,
            user,
            body.model_dump(),
        )
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/events/{event_id}/ticket-types", tags=["events"])
def list_ticket_types(event_id: UUID, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        return event_use_cases.list_ticket_types(
            repo,
            event_id,
            user,
        )
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/events/{event_id}/ticket-types/{ticket_type_id}", tags=["events"])
def update_ticket_type(event_id: UUID, ticket_type_id: UUID, body: TicketTypeDetails, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        return event_use_cases.update_ticket_type(
            repo,
            event_id,
            ticket_type_id,
            user,
            body.model_dump(),
        )
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds", status_code=201, dependencies=[Depends(require_internal)])
def create_hold(body: HoldRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return reservations.create(repo, body.order_id, body.ticket_type_id, body.quantity, body.event_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except (Conflict, CapacityUnavailable) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/holds/{hold_id}", dependencies=[Depends(require_internal)])
def get_hold(hold_id: UUID, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return reservations.get(repo, hold_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/holds/{hold_id}/begin-payment", dependencies=[Depends(require_internal)])
def begin_payment(hold_id: UUID, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return reservations.begin_payment(repo, hold_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/commit", dependencies=[Depends(require_internal)])
def commit_hold(hold_id: UUID, body: CommitRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)],
                verifier: Annotated[HttpPaymentVerifier, Depends(get_payment_verifier)]):
    try:
        return paid_holds.commit(repo, verifier, hold_id, body.charge_id)
    except PaymentVerificationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/release", dependencies=[Depends(require_internal)])
def release_hold(hold_id: UUID, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return reservations.release(repo, hold_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/release-declined", dependencies=[Depends(require_internal)])
def release_declined(hold_id: UUID, body: CommitRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)],
                     checker: Annotated[HttpPaymentVerifier, Depends(get_payment_verifier)]):
    try:
        return paid_holds.release_declined(repo, checker, hold_id, body.charge_id)
    except PaymentVerificationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/release-refunded", dependencies=[Depends(require_internal)])
def release_refunded(hold_id: UUID, body: RefundRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)],
                     checker: Annotated[HttpPaymentVerifier, Depends(get_payment_verifier)]):
    try:
        return paid_holds.release_refunded(repo, checker, hold_id, body.refund_id)
    except PaymentVerificationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/prepare-compensation", dependencies=[Depends(require_internal)])
def prepare_compensation(hold_id: UUID, body: CommitRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)],
                         checker: Annotated[HttpPaymentVerifier, Depends(get_payment_verifier)]):
    try:
        return paid_holds.prepare_compensation(repo, checker, hold_id, body.charge_id)
    except PaymentVerificationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/internal/ticket-types/{ticket_type_id}/event", dependencies=[Depends(require_internal)])
def internal_ticket_event(ticket_type_id: UUID, repo: Annotated[PostgresEvents, Depends(get_event_repository)]):
    try:
        return repo.get_by_ticket_type(ticket_type_id)
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/internal/events/{event_id}", dependencies=[Depends(require_internal)])
def internal_event(event_id: UUID, repo: Annotated[PostgresEvents, Depends(get_event_repository)]):
    try:
        return repo.get(event_id)
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/internal/projection/events", dependencies=[Depends(require_internal)])
def export_projection_events():
    url = os.getenv("AVAILABILITY_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Availability database is not configured")
    with psycopg.connect(url, row_factory=dict_row) as conn:
        rows = conn.execute("SELECT id,entity_type,entity_id,revision,payload FROM availability_outbox ORDER BY id").fetchall()
    return [{"event_id":f"availability:{row['id']}", "source":"availability", "entity_id":str(row["entity_id"]),
             "revision":row["revision"], "event_type":row["entity_type"], "schema_version":1, "payload":row["payload"]} for row in rows]
