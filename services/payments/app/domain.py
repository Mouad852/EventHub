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
