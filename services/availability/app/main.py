"""Availability development API. Authentication and organizer authorization are pending."""
import os
from typing import Annotated
from uuid import UUID
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import AwareDatetime, BaseModel, Field

from app.adapters.postgres_availability import PostgresAvailability
from app.adapters.payment_verifier import HttpPaymentVerifier, PaymentVerificationUnavailable
from app.adapters.postgres_events import PostgresEvents
from app.domain.availability import CapacityUnavailable, Conflict, NotFound
from app.domain.events import EventConflict, EventNotFound
from app.security import Principal, current_user, require_internal

app = FastAPI(title="EventHub Availability", version="0.1.0", description="Development only: authentication and authorization are not implemented.")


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


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.post("/events", status_code=201, tags=["events"])
def create_event(body: CreateEvent, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    if user.role != "organizer":
        raise HTTPException(403, "Organizer role required")
    return repo.create(organizer_id=user.user_id, **body.model_dump())


def require_event_manager(repo: PostgresEvents, event_id: UUID, user: Principal):
    event = repo.get(event_id)
    if user.role != "administrator" and (user.role != "organizer" or event.organizer_id != user.user_id):
        raise HTTPException(403, "Event access denied")
    return event


@app.get("/events", tags=["events"])
def search_events(repo: Annotated[PostgresEvents, Depends(get_event_repository)], keyword: str | None = None,
                  city: str | None = None, category: str | None = None, date_from: AwareDatetime | None = None,
                  date_to: AwareDatetime | None = None, limit: int = 50, offset: int = 0):
    if limit < 1 or limit > 100 or offset < 0 or (date_from and date_to and date_from >= date_to):
        raise HTTPException(422, "Invalid search range or pagination")
    return repo.search(keyword, city, category, date_from, date_to, limit, offset)


@app.get("/events/{event_id}", tags=["events"])
def get_event(event_id: UUID, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        event = repo.get(event_id)
        if event.status != "PUBLISHED":
            require_event_manager(repo, event_id, user)
        return event
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/events/{event_id}", tags=["events"])
def update_event(event_id: UUID, body: EventDetails, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        require_event_manager(repo, event_id, user)
        return repo.update(event_id, **body.model_dump())
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/events/{event_id}/transitions/{action}", tags=["events"])
def transition_event(event_id: UUID, action: Literal["submit", "approve", "suspend", "remove", "cancel"], repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        if action in {"approve", "suspend", "remove"} and user.role != "administrator":
            raise HTTPException(403, "Administrator role required")
        if action in {"submit", "cancel"}:
            require_event_manager(repo, event_id, user)
        return repo.transition(event_id, action)
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/events/{event_id}/ticket-types", status_code=201, tags=["events"])
def add_ticket_type(event_id: UUID, body: TicketTypeDetails, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        require_event_manager(repo, event_id, user)
        return repo.add_ticket_type(event_id, **body.model_dump())
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/events/{event_id}/ticket-types", tags=["events"])
def list_ticket_types(event_id: UUID, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        event = repo.get(event_id)
        if event.status != "PUBLISHED":
            require_event_manager(repo, event_id, user)
        return repo.list_ticket_types(event_id)
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/events/{event_id}/ticket-types/{ticket_type_id}", tags=["events"])
def update_ticket_type(event_id: UUID, ticket_type_id: UUID, body: TicketTypeDetails, repo: Annotated[PostgresEvents, Depends(get_event_repository)], user: Annotated[Principal, Depends(current_user)]):
    try:
        require_event_manager(repo, event_id, user)
        return repo.update_ticket_type(event_id, ticket_type_id, **body.model_dump())
    except EventNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except EventConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds", status_code=201, dependencies=[Depends(require_internal)])
def create_hold(body: HoldRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return repo.create_hold(body.order_id, body.ticket_type_id, body.quantity, body.event_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except (Conflict, CapacityUnavailable) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/holds/{hold_id}", dependencies=[Depends(require_internal)])
def get_hold(hold_id: UUID, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return repo.get_hold(hold_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/holds/{hold_id}/begin-payment", dependencies=[Depends(require_internal)])
def begin_payment(hold_id: UUID, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return repo.begin_payment(hold_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/commit", dependencies=[Depends(require_internal)])
def commit_hold(hold_id: UUID, body: CommitRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)],
                verifier: Annotated[HttpPaymentVerifier, Depends(get_payment_verifier)]):
    try:
        payment = verifier.get(body.charge_id)
        return repo.commit_hold(hold_id, payment)
    except PaymentVerificationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/release", dependencies=[Depends(require_internal)])
def release_hold(hold_id: UUID, repo: Annotated[PostgresAvailability, Depends(get_repository)]):
    try:
        return repo.release_hold(hold_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/holds/{hold_id}/release-declined", dependencies=[Depends(require_internal)])
def release_declined(hold_id: UUID, body: CommitRequest, repo: Annotated[PostgresAvailability, Depends(get_repository)],
                     checker: Annotated[HttpPaymentVerifier, Depends(get_payment_verifier)]):
    try:
        return repo.release_declined(hold_id, checker.get(body.charge_id))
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
        return repo.release_refunded(hold_id, checker.get_refund(body.refund_id))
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
