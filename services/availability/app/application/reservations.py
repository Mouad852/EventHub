"""Reservation workflows use a storage port with atomic operations."""
from uuid import UUID

from app.application.ports import ReservationRepository
from app.domain.availability import Hold, validate_quantity


def create(repo: ReservationRepository, order_id: UUID, ticket_type_id: UUID,
           quantity: int, event_id: UUID | None = None) -> Hold:
    validate_quantity(quantity)
    return repo.create_hold(order_id, ticket_type_id, quantity, event_id)


def get(repo: ReservationRepository, hold_id: UUID) -> Hold:
    return repo.get_hold(hold_id)


def begin_payment(repo: ReservationRepository, hold_id: UUID) -> Hold:
    return repo.begin_payment(hold_id)


def release(repo: ReservationRepository, hold_id: UUID) -> Hold:
    return repo.release_hold(hold_id)
