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


class AvailabilityRepository(Protocol):
    def create_hold(self, order_id: UUID, ticket_type_id: UUID, quantity: int) -> Hold: ...
    def begin_payment(self, hold_id: UUID) -> Hold: ...
    def commit_hold(self, hold_id: UUID, payment: VerifiedPayment) -> Hold: ...
    def release_hold(self, hold_id: UUID) -> Hold: ...
