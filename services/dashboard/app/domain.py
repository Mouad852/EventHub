"""Pure projection logic for an ordered, possibly incomplete order stream."""
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class OrderView:
    event_id: UUID | None = None
    quantity: int | None = None
    unit_price_minor: int | None = None
    currency: str | None = None
    confirmed: bool = False
    refunded: bool = False
    cancelled: bool = False
    redacted: bool = False
    applied_revision: int = 0


def project_order(events: list[tuple[int, str, dict]]) -> OrderView:
    if any(name == "OrderRedacted" for _, name, _ in events):
        return OrderView(redacted=True, applied_revision=2147483647)
    values = {"event_id":None,"quantity":None,"unit_price_minor":None,"currency":None,
              "confirmed":False,"refunded":False,"cancelled":False,"redacted":False,"applied_revision":0}
    known = {"OrderCreated","HoldAcquired","PaymentStarted","PaymentSucceeded","PaymentDeclined",
             "TicketsIssued","OrderConfirmed","CancellationRequested","CancellationRejected",
             "TicketsCancelled","RefundSucceeded","OrderCancelled","BookingCompensationStarted"}
    for revision, name, data in events:
        if revision != values["applied_revision"] + 1:
            break
        if name not in known:
            raise ValueError(f"Unsupported order event: {name}")
        if revision == 1 and name != "OrderCreated":
            raise ValueError("Order stream must start with OrderCreated")
        if name == "OrderCreated":
            if revision != 1:
                raise ValueError("Duplicate OrderCreated")
            values["event_id"] = UUID(data["event_id"])
            values["quantity"] = data["quantity"]
        elif name == "HoldAcquired":
            values["unit_price_minor"] = data.get("unit_price_minor")
            values["currency"] = data.get("currency")
        elif name == "OrderConfirmed":
            values["confirmed"] = True
        elif name == "RefundSucceeded":
            values["refunded"] = True
        elif name == "OrderCancelled":
            values["cancelled"] = True
        values["applied_revision"] = revision
    return OrderView(**values)


@dataclass(frozen=True)
class TicketView:
    order_id: UUID | None = None
    status: str | None = None
    redacted: bool = False
    applied_revision: int = 0


def project_ticket(events: list[tuple[int, str, dict]]) -> TicketView:
    if any(name == "TicketRedacted" for _, name, _ in events):
        return TicketView(redacted=True, applied_revision=2147483647)
    view = TicketView()
    for revision, name, data in events:
        if revision != view.applied_revision + 1:
            break
        if name == "TicketIssued" and revision == 1 and view.status is None:
            view = TicketView(order_id=UUID(data["order_id"]), status="ISSUED", applied_revision=revision)
        elif name == "TicketCheckedIn" and view.status == "ISSUED":
            view = TicketView(order_id=view.order_id, status="CHECKED_IN", applied_revision=revision)
        elif name == "TicketCancelled" and view.status in {"ISSUED", "CHECKED_IN"}:
            view = TicketView(order_id=view.order_id, status="CANCELLED", applied_revision=revision)
        else:
            raise ValueError("Invalid ticket event sequence")
    return view
