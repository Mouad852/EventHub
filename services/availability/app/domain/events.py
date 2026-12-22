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


def validate_event_edit(status: str) -> None:
    if status in {"REMOVED", "CANCELLED"}:
        raise EventConflict("Cannot edit a removed or cancelled event")


def validate_ticket_type_change(status: str, *, adding: bool) -> None:
    if status in {"REMOVED", "CANCELLED"}:
        if adding:
            raise EventConflict(
                "Cannot add ticket types to a removed or cancelled event"
            )
        raise EventConflict("Cannot edit ticket types for this event")


def validate_ticket_capacity(capacity: int, used: int) -> None:
    if capacity < used:
        raise EventConflict("Capacity cannot be below held and sold tickets")


def validate_submission(ticket_type_count: int) -> None:
    if ticket_type_count <= 0:
        raise EventConflict(
            "An event needs at least one ticket type before submission"
        )
