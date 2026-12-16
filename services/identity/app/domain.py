from dataclasses import dataclass
from uuid import UUID


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


@dataclass(frozen=True)
class User:
    user_id: UUID
    email: str
    display_name: str
    role: str
    blocked: bool
