"""Event-management use cases independent of FastAPI and PostgreSQL."""

from typing import Protocol
from uuid import UUID
from datetime import datetime

from app.application.event_access import (
    authorize_event_manager,
    authorize_moderation,
    authorize_organizer,
)
from app.domain.events import Event


class Actor(Protocol):
    user_id: UUID
    role: str


class EventRepository(Protocol):
    def create(self, organizer_id: UUID, **details) -> Event: ...

    def get(self, event_id: UUID) -> Event: ...

    def update(self, event_id: UUID, **details) -> Event: ...

    def transition(self, event_id: UUID, action: str) -> Event: ...

    def add_ticket_type(self, event_id: UUID, **details) -> dict: ...

    def list_ticket_types(self, event_id: UUID) -> list[dict]: ...

    def update_ticket_type(
        self,
        event_id: UUID,
        ticket_type_id: UUID,
        **details,
    ) -> dict: ...

    def search(
        self,
        keyword: str | None,
        city: str | None,
        category: str | None,
        date_from: datetime | None,
        date_to: datetime | None,
        limit: int,
        offset: int,
    ) -> list[Event]: ...

    def list_managed(
        self,
        organizer_id: UUID | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[Event]: ...


def _require_manager(
    repo: EventRepository,
    event_id: UUID,
    actor: Actor,
) -> Event:
    event = repo.get(event_id)

    authorize_event_manager(
        actor.user_id,
        actor.role,
        event.organizer_id,
    )

    return event


def create(
    repo: EventRepository,
    actor: Actor,
    details: dict,
) -> Event:
    authorize_organizer(actor.role)
    return repo.create(organizer_id=actor.user_id, **details)


def get_visible(
    repo: EventRepository,
    event_id: UUID,
    actor: Actor,
) -> Event:
    event = repo.get(event_id)

    if event.status != "PUBLISHED":
        authorize_event_manager(
            actor.user_id,
            actor.role,
            event.organizer_id,
        )

    return event


def update(
    repo: EventRepository,
    event_id: UUID,
    actor: Actor,
    details: dict,
) -> Event:
    _require_manager(repo, event_id, actor)
    return repo.update(event_id, **details)


def transition(
    repo: EventRepository,
    event_id: UUID,
    action: str,
    actor: Actor,
) -> Event:
    if action in {"approve", "suspend", "remove"}:
        authorize_moderation(actor.role)
    elif action in {"submit", "cancel"}:
        _require_manager(repo, event_id, actor)
    else:
        raise ValueError("Unsupported event action")

    return repo.transition(event_id, action)


def add_ticket_type(
    repo: EventRepository,
    event_id: UUID,
    actor: Actor,
    details: dict,
) -> dict:
    _require_manager(repo, event_id, actor)
    return repo.add_ticket_type(event_id, **details)


def list_ticket_types(
    repo: EventRepository,
    event_id: UUID,
    actor: Actor,
) -> list[dict]:
    get_visible(repo, event_id, actor)
    return repo.list_ticket_types(event_id)


def update_ticket_type(
    repo: EventRepository,
    event_id: UUID,
    ticket_type_id: UUID,
    actor: Actor,
    details: dict,
) -> dict:
    _require_manager(repo, event_id, actor)
    return repo.update_ticket_type(event_id, ticket_type_id, **details)


class InvalidEventQuery(Exception):
    pass


def _validate_pagination(limit: int, offset: int) -> None:
    if not 1 <= limit <= 100 or offset < 0:
        raise InvalidEventQuery("Invalid pagination")


def search(
    repo: EventRepository,
    keyword: str | None,
    city: str | None,
    category: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
    limit: int,
    offset: int,
) -> list[Event]:
    if(
        limit < 1
        or limit > 100
        or offset < 0
        or (date_from and date_to and date_from >= date_to)
    ):
        raise InvalidEventQuery("Invalid search range or pagination")

    return repo.search(
        keyword,
        city,
        category,
        date_from,
        date_to,
        limit,
        offset,
    )


def list_organizer_events(
    repo: EventRepository,
    actor: Actor,
    limit: int,
    offset: int,
) -> list[Event]:
    authorize_organizer(actor.role)
    _validate_pagination(limit, offset)

    return repo.list_managed(actor.user_id, None, limit, offset)


def list_admin_events(
    repo: EventRepository,
    actor: Actor,
    status: str | None,
    limit: int,
    offset: int,
) -> list[Event]:
    authorize_moderation(actor.role)
    _validate_pagination(limit, offset)

    return repo.list_managed(None, status, limit, offset)
