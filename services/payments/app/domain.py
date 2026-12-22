from dataclasses import dataclass
from uuid import UUID


class PaymentConflict(Exception):
    pass


class PaymentNotFound(Exception):
    pass


@dataclass(frozen=True)
class Charge:
    charge_id: UUID
    order_id: UUID
    amount_minor: int
    currency: str
    status: str


@dataclass(frozen=True)
class Refund:
    refund_id: UUID
    charge_id: UUID
    status: str


def validate_charge_retry(existing: Charge, order_id: UUID, amount_minor: int, currency: str) -> None:
    if (existing.order_id, existing.amount_minor, existing.currency) != (order_id, amount_minor, currency):
        raise PaymentConflict("Idempotency key used with different payment details")


def validate_refundable(charge: Charge | None) -> None:
    if charge is None:
        raise PaymentNotFound("Charge not found")
    if charge.status != "SUCCEEDED":
        raise PaymentConflict("Only successful charges can be refunded")


def validate_refund_retry(existing: Refund | None, charge_id: UUID) -> Refund:
    if existing is None or existing.charge_id != charge_id:
        raise PaymentConflict("Refund key or charge already used")
    return existing
