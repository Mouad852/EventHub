from typing import Protocol
from uuid import UUID

from app.domain import Ticket


class InvalidReservation(Exception):
    pass


class VerificationUnavailable(Exception):
    pass


class AuthorizationUnavailable(Exception):
    pass


class TicketRepository(Protocol):
    def issue(self, order_id: UUID, hold_id: UUID, charge_id: UUID, quantity: int) -> list[Ticket]: ...
    def get(self, ticket_id: UUID) -> Ticket: ...
    def get_by_code(self, code: str) -> Ticket: ...
    def list_for_order(self, order_id: UUID) -> list[Ticket]: ...
    def check_in(self, code: str) -> Ticket: ...
    def cancel_order(self, order_id: UUID, force: bool = False) -> list[Ticket]: ...
    def block_issuance(self, order_id: UUID, hold_id: UUID, charge_id: UUID) -> list[Ticket]: ...


class ReservationVerifier(Protocol):
    def verify(self, hold_id: UUID) -> tuple[UUID, UUID, int]: ...


class AuthorizationFacts(Protocol):
    def order_owner(self, order_id: UUID) -> UUID: ...
    def event_organizer(self, hold_id: UUID) -> UUID: ...
