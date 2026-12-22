"""Framework-independent access rules for notification operations."""
from typing import Protocol
from uuid import UUID


class Actor(Protocol):
    user_id: UUID
    role: str


class OperationsAccessDenied(Exception):
    pass


class InvalidPagination(ValueError):
    pass


def authorize_administrator(actor: Actor) -> None:
    if actor.role != "administrator":
        raise OperationsAccessDenied("Administrator role required")


def validate_pagination(limit: int, offset: int) -> None:
    if not 1 <= limit <= 100 or offset < 0:
        raise InvalidPagination("Invalid pagination")
