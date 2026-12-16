from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


class EventNotFound(Exception):
    pass


class EventConflict(Exception):
    pass


@dataclass(frozen=True)
class Event:
    event_id: UUID
    organizer_id: UUID
    title: str
    description: str
    venue: str
    city: str
    category: str
    starts_at: datetime
    status: str


TRANSITIONS = {
    "submit": {"DRAFT": "PENDING", "SUSPENDED": "PENDING"},
    "approve": {"PENDING": "PUBLISHED"},
    "suspend": {"PUBLISHED": "SUSPENDED"},
    "remove": {"DRAFT": "REMOVED", "PENDING": "REMOVED", "PUBLISHED": "REMOVED", "SUSPENDED": "REMOVED"},
    "cancel": {"DRAFT": "CANCELLED", "PENDING": "CANCELLED", "PUBLISHED": "CANCELLED", "SUSPENDED": "CANCELLED"},
}


def next_status(status: str, action: str) -> str:
    try:
        return TRANSITIONS[action][status]
    except KeyError as exc:
        raise EventConflict(f"Cannot {action} an event in {status} state") from exc
