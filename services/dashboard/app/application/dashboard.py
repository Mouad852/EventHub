"""Dashboard workflows independent of FastAPI and PostgreSQL."""
from typing import Callable, Protocol
from uuid import UUID


class DashboardAccessDenied(Exception):
    pass


class SourceUnavailable(Exception):
    pass


class SourceNotFound(Exception):
    pass


class Actor(Protocol):
    user_id: UUID
    role: str


class Projection(Protocol):
    def get_event(self, event_id: UUID) -> dict: ...
    def rebuild(self, fetch: Callable[[], list[dict]]) -> int: ...


class ProjectionSources(Protocol):
    def get_organizer(self, event_id: UUID) -> UUID: ...
    def fetch_events(self) -> list[dict]: ...


def get_event_dashboard(
    projection: Projection, actor: Actor, event_id: UUID,
    get_organizer: Callable[[UUID], UUID],
) -> dict:
    organizer_id = get_organizer(event_id)
    if actor.role != "administrator" and (
        actor.role != "organizer" or actor.user_id != organizer_id
    ):
        raise DashboardAccessDenied("Event dashboard access denied")
    return projection.get_event(event_id)


def rebuild_projection(
    projection: Projection, actor: Actor, fetch: Callable[[], list[dict]],
) -> int:
    if actor.role != "administrator":
        raise DashboardAccessDenied("Administrator role required")
    return projection.rebuild(fetch)
