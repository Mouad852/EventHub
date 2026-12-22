from dataclasses import dataclass
from uuid import UUID


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


class AccessDenied(Exception):
    pass


@dataclass(frozen=True)
class User:
    user_id: UUID
    email: str
    display_name: str
    role: str
    blocked: bool


def validate_public_role(role: str) -> None:
    if role not in {"attendee", "organizer"}:
        raise ValueError("Invalid registration role")


def validate_administrator(actor: User) -> None:
    if actor.blocked or actor.role != "administrator":
        raise AccessDenied("Administrator role required")


def validate_block(actor: User, target_id: UUID, blocked: bool) -> None:
    validate_administrator(actor)
    if blocked and actor.user_id == target_id:
        raise Conflict("Cannot block your own account")


def validate_pagination(limit: int, offset: int) -> None:
    if limit < 1 or limit > 100 or offset < 0:
        raise ValueError("Invalid pagination")
