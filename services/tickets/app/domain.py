from dataclasses import dataclass
from uuid import UUID


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


@dataclass(frozen=True)
class Ticket:
    ticket_id: UUID
    order_id: UUID
    hold_id: UUID
    code: str
    status: str


@dataclass(frozen=True)
class TicketChange:
    ticket_id: UUID
    event_type: str
    data: dict


def validate_quantity(quantity: int) -> None:
    if quantity <= 0:
        raise ValueError("Quantity must be positive")


def decide_issuance(hold_id: UUID, charge_id: UUID, quantity: int,
                    blocked: bool, existing: tuple[UUID, UUID, int] | None) -> bool:
    """Return whether a new issuance is required; the caller holds the order lock."""
    validate_quantity(quantity)
    if blocked:
        raise Conflict("Ticket issuance is blocked for this order")
    if existing is not None:
        if existing != (hold_id, charge_id, quantity):
            raise Conflict("Order already issued with different reservation details")
        return False
    return True


def validate_issuance_block(hold_id: UUID, charge_id: UUID,
                            blocked: tuple[UUID, UUID] | None,
                            existing: tuple[UUID, UUID] | None) -> None:
    expected = (hold_id, charge_id)
    if (blocked is not None and blocked != expected) or (existing is not None and existing != expected):
        raise Conflict("Reservation or payment does not match ticket issuance")


def decide_check_in(ticket: Ticket) -> TicketChange:
    if ticket.status != "ISSUED":
        raise Conflict("Ticket is not available for check-in")
    return TicketChange(ticket.ticket_id, "TicketCheckedIn", {})


def decide_cancellation(tickets: list[Ticket], reason: str) -> list[TicketChange]:
    """Decide the whole order before writing any events."""
    if reason not in {"attendee_cancellation", "event_cancelled", "issuance_compensation"}:
        raise ValueError("Unsupported cancellation reason")
    if not tickets and reason != "issuance_compensation":
        raise NotFound("Order has no tickets")
    if any(ticket.status == "CHECKED_IN" for ticket in tickets):
        if reason == "issuance_compensation":
            raise Conflict("Used tickets require manual review")
        if reason == "attendee_cancellation":
            raise Conflict("An already-used ticket cannot be refunded")
    return [TicketChange(ticket.ticket_id, "TicketCancelled", {"reason": reason})
            for ticket in tickets
            if ticket.status == "ISSUED" or (ticket.status == "CHECKED_IN" and reason == "event_cancelled")]


def replay(events: list[tuple[str, int, dict]]) -> Ticket:
    if not events:
        raise ValueError("Ticket event stream is empty")
    ticket = None
    for name, version, data in events:
        if version != 1:
            raise ValueError(f"Unsupported ticket event version: {version}")
        if name == "TicketIssued" and ticket is None:
            ticket = Ticket(UUID(data["ticket_id"]), UUID(data["order_id"]), UUID(data["hold_id"]), data["code"], "ISSUED")
        elif name == "TicketCheckedIn" and ticket and ticket.status == "ISSUED":
            ticket = Ticket(ticket.ticket_id, ticket.order_id, ticket.hold_id, ticket.code, "CHECKED_IN")
        elif name == "TicketCancelled" and ticket and ticket.status in {"ISSUED", "CHECKED_IN"}:
            ticket = Ticket(ticket.ticket_id, ticket.order_id, ticket.hold_id, ticket.code, "CANCELLED")
        else:
            raise ValueError("Invalid ticket event sequence")
    if ticket is None:
        raise ValueError("TicketIssued must be first")
    return ticket
