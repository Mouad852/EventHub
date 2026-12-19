"""Ticket API for local development; authorization and cancellation are pending."""
import os
from typing import Annotated
from uuid import UUID
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from app.domain import Conflict, NotFound
from app.repository import PostgresTickets
from app.verification import HttpReservationVerifier, InvalidReservation, VerificationUnavailable
from app.access import AccessChecker, access_checker
from app.security import Principal, current_user, require_internal
from app.tracing import configure
from app.storage import ticket_document_storage, TicketStorageUnavailable

app = FastAPI(title="EventHub Tickets", version="0.1.0", description="Development API with role and ownership checks.")
configure("eventhub-tickets", app)


def repository():
    url = os.getenv("TICKETS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Tickets database is not configured")
    return PostgresTickets(url)


def verifier():
    availability, payments = os.getenv("AVAILABILITY_URL"), os.getenv("PAYMENT_PROVIDER_URL")
    if not availability or not payments:
        raise HTTPException(503, "Reservation verification is not configured")
    return HttpReservationVerifier(availability, payments)


class IssueRequest(BaseModel):
    hold_id: UUID


class CheckInRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class CancelTicketsRequest(BaseModel):
    force: bool = False


class BlockIssuanceRequest(BaseModel):
    hold_id: UUID
    charge_id: UUID


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.post("/issues", status_code=201, dependencies=[Depends(require_internal)])
def issue(body: IssueRequest, repo: Annotated[PostgresTickets, Depends(repository)], checker: Annotated[HttpReservationVerifier, Depends(verifier)]):
    try:
        order_id, charge_id, quantity = checker.verify(body.hold_id)
        return repo.issue(order_id, body.hold_id, charge_id, quantity)
    except InvalidReservation as exc:
        raise HTTPException(409, str(exc)) from exc
    except VerificationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, repo: Annotated[PostgresTickets, Depends(repository)], user: Annotated[Principal, Depends(current_user)], access: Annotated[AccessChecker, Depends(access_checker)]):
    try:
        ticket = repo.get(ticket_id)
        if user.role != "administrator" and access.order_owner(ticket.order_id) != user.user_id:
            raise HTTPException(403, "Ticket access denied")
        return ticket
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/orders/{order_id}/tickets")
def list_order_tickets(order_id: UUID, repo: Annotated[PostgresTickets, Depends(repository)], user: Annotated[Principal, Depends(current_user)], access: Annotated[AccessChecker, Depends(access_checker)]):
    if user.role != "administrator" and access.order_owner(order_id) != user.user_id:
        raise HTTPException(403, "Ticket access denied")
    return repo.list_for_order(order_id)


@app.post("/orders/{order_id}/cancel-tickets", dependencies=[Depends(require_internal)])
def cancel_order_tickets(order_id: UUID, body: CancelTicketsRequest, repo: Annotated[PostgresTickets, Depends(repository)]):
    try:
        return repo.cancel_order(order_id, force=body.force)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/internal/orders/{order_id}/block-issuance", dependencies=[Depends(require_internal)])
def block_issuance(order_id: UUID, body: BlockIssuanceRequest, repo: Annotated[PostgresTickets, Depends(repository)]):
    try:
        return {"status":"BLOCKED", "tickets":repo.block_issuance(order_id, body.hold_id, body.charge_id)}
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/tickets/{ticket_id}/download", response_class=PlainTextResponse)
def download_ticket(ticket_id: UUID, repo: Annotated[PostgresTickets, Depends(repository)], user: Annotated[Principal, Depends(current_user)], access: Annotated[AccessChecker, Depends(access_checker)]):
    try:
        ticket = repo.get(ticket_id)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    if user.role != "administrator" and access.order_owner(ticket.order_id) != user.user_id:
        raise HTTPException(403, "Ticket access denied")
    content = (f"EventHub ticket\nTicket: {ticket.ticket_id}\nOrder: {ticket.order_id}\n"
               f"Code: {ticket.code}\nStatus: {ticket.status}\n")
    try:
        document = ticket_document_storage().store_and_read(ticket_id, content.encode("utf-8"))
    except TicketStorageUnavailable as exc:
        raise HTTPException(503, "Ticket document storage is unavailable") from exc
    return PlainTextResponse(document.decode("utf-8"), headers={"Content-Disposition": f'attachment; filename="ticket-{ticket_id}.txt"', "Cache-Control":"no-store"})


@app.post("/check-in")
def check_in(body: CheckInRequest, repo: Annotated[PostgresTickets, Depends(repository)], user: Annotated[Principal, Depends(current_user)], access: Annotated[AccessChecker, Depends(access_checker)]):
    try:
        ticket = repo.get_by_code(body.code)
        if user.role != "administrator" and (user.role != "organizer" or access.event_organizer(ticket.hold_id) != user.user_id):
            raise HTTPException(403, "Organizer access required")
        return repo.check_in(body.code)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
