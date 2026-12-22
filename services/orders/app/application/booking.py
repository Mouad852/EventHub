"""One booking-saga step using an outward-facing service port."""
from typing import Protocol


class RemoteError(Exception):
    def __init__(self, service: str, status: int | None):
        super().__init__(f"{service} request failed ({status or 'unavailable'})")
        self.service = service
        self.status = status


class BookingServices(Protocol):
    def hold(self, order): ...
    def begin_payment(self, hold_id): ...
    def charge(self, order, context): ...
    def commit(self, context): ...
    def prepare_compensation(self, context): ...
    def release_declined(self, context): ...
    def issue(self, context): ...
    def cancel_tickets(self, order, context): ...
    def block_issuance(self, order, context): ...
    def refund(self, order, context): ...
    def release_refunded(self, context): ...


def advance(services: BookingServices, stage, order, context):
    if stage == "HOLD":
        hold = services.hold(order)
        if hold["status"] != "ACTIVE":
            return "CANCELLED", "OrderCancelled", {"reason": "hold_unavailable"}
        context.update({key: hold[key] for key in ("hold_id", "unit_price_minor", "currency")})
        return "BEGIN", "HoldAcquired", {"hold_id": context["hold_id"], "unit_price_minor": context["unit_price_minor"], "currency": context["currency"]}
    if stage == "BEGIN":
        services.begin_payment(context["hold_id"])
        return "CHARGE", "PaymentStarted", {"hold_id": context["hold_id"]}
    if stage == "CHARGE":
        charge = services.charge(order, context)
        if charge["order_id"] != str(order.order_id) or charge["amount_minor"] != context["unit_price_minor"] * order.quantity or charge["currency"] != context["currency"]:
            raise RemoteError("payment", None)
        context["charge_id"] = charge["charge_id"]
        if charge["status"] == "SUCCEEDED":
            return "COMMIT", "PaymentSucceeded", {"charge_id": charge["charge_id"]}
        if charge["status"] == "DECLINED":
            return "RELEASE", "PaymentDeclined", {"charge_id": charge["charge_id"]}
        raise RemoteError("payment", None)
    if stage == "RELEASE":
        services.release_declined(context)
        return "CANCELLED", "OrderCancelled", {"reason": "payment_declined"}
    if stage == "COMMIT":
        services.commit(context)
        return "ISSUE", None, None
    if stage == "ISSUE":
        tickets = services.issue(context)
        if (not isinstance(tickets, list) or len(tickets) != order.quantity
            or any(not isinstance(t, dict) or not isinstance(t.get("ticket_id"), str)
                   or t.get("order_id") != str(order.order_id) or t.get("hold_id") != context["hold_id"]
                   or t.get("status") != "ISSUED" for t in tickets)
            or len({t["ticket_id"] for t in tickets}) != order.quantity):
            raise RemoteError("tickets", None)
        context["ticket_ids"] = [t["ticket_id"] for t in tickets]
        return "CONFIRM", "TicketsIssued", {"ticket_ids": context["ticket_ids"]}
    if stage == "CONFIRM":
        return ("EVENT_CANCEL_REQUEST" if context.get("organizer_cancel") else "COMPLETED"), "OrderConfirmed", {}
    if stage == "EVENT_CANCEL_REQUEST":
        return "CANCEL_TICKETS", "CancellationRequested", {"reason": "event_cancelled"}
    if stage == "CANCEL_TICKETS":
        tickets = services.cancel_tickets(order, context)
        if len(tickets) != order.quantity or any(t["order_id"] != str(order.order_id) or t["status"] != "CANCELLED" for t in tickets):
            raise RemoteError("tickets", None)
        return "REFUND", "TicketsCancelled", {"ticket_ids": [t["ticket_id"] for t in tickets]}
    if stage == "COMPENSATE_PREPARE":
        hold = services.prepare_compensation(context)
        if (not isinstance(hold, dict) or hold.get("hold_id") != context["hold_id"]
            or hold.get("order_id") != str(order.order_id) or hold.get("payment_charge_id") != context["charge_id"]
            or hold.get("status") not in {"PAYMENT_IN_PROGRESS", "SOLD"}):
            raise RemoteError("availability", None)
        return "COMPENSATE_TICKETS", None, None
    if stage == "COMPENSATE_TICKETS":
        result = services.block_issuance(order, context)
        tickets = result.get("tickets") if isinstance(result, dict) else None
        if (not isinstance(result, dict) or result.get("status") != "BLOCKED" or not isinstance(tickets, list)
            or any(not isinstance(t, dict) or not isinstance(t.get("ticket_id"), str)
                   or t.get("order_id") != str(order.order_id) or t.get("status") != "CANCELLED" for t in tickets)):
            raise RemoteError("tickets", None)
        return "REFUND", "TicketsCancelled", {"ticket_ids":[t["ticket_id"] for t in tickets]}
    if stage == "REFUND":
        refund = services.refund(order, context)
        if refund["charge_id"] != context["charge_id"] or refund["status"] != "SUCCEEDED":
            raise RemoteError("payment", None)
        context["refund_id"] = refund["refund_id"]
        return "RELEASE_REFUNDED", "RefundSucceeded", {"refund_id": context["refund_id"]}
    if stage == "RELEASE_REFUNDED":
        result = services.release_refunded(context)
        if result.get("status") != "RELEASED":
            raise RemoteError("availability", None)
        reason = context.get("compensation_reason") or ("event_cancelled" if context.get("organizer_cancel") else "attendee_cancellation")
        return "CANCELLED", "OrderCancelled", {"reason": reason}
    raise ValueError(f"Unexpected saga stage: {stage}")
