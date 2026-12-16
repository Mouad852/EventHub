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
