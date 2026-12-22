from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


class NotFound(Exception):
    pass


class CapacityUnavailable(Exception):
    pass


class Conflict(Exception):
    pass


@dataclass(frozen=True)
class Hold:
    hold_id: UUID
    order_id: UUID
    ticket_type_id: UUID
    quantity: int
    status: str
    expires_at: datetime
    unit_price_minor: int | None
    currency: str | None
    payment_charge_id: UUID | None


@dataclass(frozen=True)
class VerifiedPayment:
    charge_id: UUID
    order_id: UUID
    amount_minor: int
    currency: str
    status: str


@dataclass(frozen=True)
class VerifiedRefund:
    refund_id: UUID
    charge_id: UUID
    status: str


@dataclass(frozen=True)
class HoldState:
    """Payment-related state read while the inventory lock is held."""
    hold: Hold
    compensation_pending: bool
    refund_id: UUID | None


def validate_quantity(quantity: int) -> None:
    if quantity <= 0:
        raise ValueError("Quantity must be positive")


def validate_event(event_id: UUID, status: str, requested_event_id: UUID | None = None) -> None:
    if status != "PUBLISHED":
        raise Conflict("Event is not published")
    validate_event_match(event_id, requested_event_id)


def validate_event_match(event_id: UUID, requested_event_id: UUID | None) -> None:
    if requested_event_id is not None and event_id != requested_event_id:
        raise Conflict("Ticket type does not belong to event")


def validate_hold_retry(existing: Hold, ticket_type_id: UUID, quantity: int) -> None:
    if existing.ticket_type_id != ticket_type_id or existing.quantity != quantity:
        raise Conflict("Order already has a different hold")


def validate_inventory(event_id: UUID, requested_event_id: UUID | None,
                       price_minor: int | None, currency: str | None) -> None:
    validate_event_match(event_id, requested_event_id)
    if price_minor is None or currency is None:
        raise Conflict("Ticket type has no configured price")


def validate_capacity(capacity: int, used: int, quantity: int) -> None:
    validate_quantity(quantity)
    if used + quantity > capacity:
        raise CapacityUnavailable("Not enough capacity")


def validate_begin_payment_retry(status: str) -> None:
    """The adapter attempts the expiry-sensitive update using database time first."""
    if status != "PAYMENT_IN_PROGRESS":
        raise Conflict("Hold is expired or cannot enter payment")


def _payment_matches(hold: Hold, payment: VerifiedPayment, status: str) -> bool:
    return (payment.status == status and payment.order_id == hold.order_id
            and hold.unit_price_minor is not None and hold.currency is not None
            and payment.amount_minor == hold.unit_price_minor * hold.quantity
            and payment.currency == hold.currency)


def validate_commit(state: HoldState, payment: VerifiedPayment | None) -> None:
    hold = state.hold
    if state.compensation_pending:
        raise Conflict("Hold is fenced for compensation")
    if payment is None or not _payment_matches(hold, payment, "SUCCEEDED"):
        raise Conflict("Payment does not match the hold")
    if hold.status == "SOLD" and hold.payment_charge_id != payment.charge_id:
        raise Conflict("Hold was committed using a different charge")


def validate_declined_release(state: HoldState, payment: VerifiedPayment) -> None:
    if (state.compensation_pending or state.hold.payment_charge_id is not None
            or not _payment_matches(state.hold, payment, "DECLINED")):
        raise Conflict("Declined payment does not match the hold")


def validate_compensation(state: HoldState, payment: VerifiedPayment) -> None:
    hold = state.hold
    if not _payment_matches(hold, payment, "SUCCEEDED"):
        raise Conflict("Payment does not match the hold")
    if hold.status not in {"PAYMENT_IN_PROGRESS", "SOLD"}:
        raise Conflict("Hold cannot enter compensation")
    if hold.payment_charge_id not in (None, payment.charge_id):
        raise Conflict("Hold belongs to a different charge")
    if hold.status == "SOLD" and hold.payment_charge_id != payment.charge_id:
        raise Conflict("Sold hold has no matching charge")


def should_release_refunded(state: HoldState, refund: VerifiedRefund) -> bool:
    """Return False for an already completed retry, True for a new release."""
    hold = state.hold
    if refund.status != "SUCCEEDED" or hold.payment_charge_id != refund.charge_id:
        raise Conflict("Refund does not match the hold's payment")
    if hold.status == "RELEASED" and state.refund_id == refund.refund_id:
        return False
    if hold.status != "SOLD" and not (hold.status == "PAYMENT_IN_PROGRESS" and state.compensation_pending):
        raise Conflict("Only a sold or fenced paid hold can be released after refund")
    return True


class AvailabilityRepository(Protocol):
    def create_hold(self, order_id: UUID, ticket_type_id: UUID, quantity: int) -> Hold: ...
    def begin_payment(self, hold_id: UUID) -> Hold: ...
    def commit_hold(self, hold_id: UUID, payment: VerifiedPayment) -> Hold: ...
    def release_hold(self, hold_id: UUID) -> Hold: ...
