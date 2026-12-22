"""Ticket workflows. Adapters own network access and atomic persistence."""
from dataclasses import dataclass
from uuid import UUID

from app.application.ports import AuthorizationFacts, ReservationVerifier, TicketRepository
from app.domain import Ticket


class AccessDenied(Exception):
    pass


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    role: str


def issue(repo: TicketRepository, verifier: ReservationVerifier, hold_id: UUID) -> list[Ticket]:
    order_id, charge_id, quantity = verifier.verify(hold_id)
    return repo.issue(order_id, hold_id, charge_id, quantity)


def _authorize_owner(actor: Actor, access: AuthorizationFacts, order_id: UUID) -> None:
    if actor.role != "administrator" and access.order_owner(order_id) != actor.user_id:
        raise AccessDenied("Ticket access denied")


def get(repo: TicketRepository, access: AuthorizationFacts, actor: Actor, ticket_id: UUID) -> Ticket:
    ticket = repo.get(ticket_id)
    _authorize_owner(actor, access, ticket.order_id)
    return ticket


def list_for_order(repo: TicketRepository, access: AuthorizationFacts, actor: Actor, order_id: UUID) -> list[Ticket]:
    _authorize_owner(actor, access, order_id)
    return repo.list_for_order(order_id)


def check_in(repo: TicketRepository, access: AuthorizationFacts, actor: Actor, code: str) -> Ticket:
    ticket = repo.get_by_code(code)
    if actor.role != "administrator" and (actor.role != "organizer" or access.event_organizer(ticket.hold_id) != actor.user_id):
        raise AccessDenied("Organizer access required")
    # The repository rechecks ticket state under its transaction lock.
    return repo.check_in(code)


def cancel_order(repo: TicketRepository, order_id: UUID, force: bool = False) -> list[Ticket]:
    return repo.cancel_order(order_id, force=force)


def block_issuance(repo: TicketRepository, order_id: UUID, hold_id: UUID, charge_id: UUID) -> list[Ticket]:
    return repo.block_issuance(order_id, hold_id, charge_id)
