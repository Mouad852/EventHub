"""Dashboard access decisions without FastAPI, PostgreSQL or network calls."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.dashboard import (
    DashboardAccessDenied, get_event_dashboard, rebuild_projection,
)


class Projection:
    def __init__(self):
        self.lookups = []
        self.rebuilds = 0

    def get_event(self, event_id):
        self.lookups.append(event_id)
        return {"tickets_sold": 4}

    def rebuild(self, fetch):
        self.rebuilds += 1
        return len(fetch())


def test_organizer_and_administrator_can_read_dashboard():
    projection = Projection()
    event_id, organizer_id = uuid4(), uuid4()
    get_organizer = lambda _: organizer_id
    owner = SimpleNamespace(user_id=organizer_id, role="organizer")
    admin = SimpleNamespace(user_id=uuid4(), role="administrator")
    assert get_event_dashboard(projection, owner, event_id, get_organizer) == {"tickets_sold": 4}
    assert get_event_dashboard(projection, admin, event_id, get_organizer) == {"tickets_sold": 4}
    assert projection.lookups == [event_id, event_id]


def test_other_users_cannot_read_dashboard_projection():
    projection = Projection()
    organizer_id = uuid4()
    for actor in (SimpleNamespace(user_id=uuid4(), role="organizer"),
                  SimpleNamespace(user_id=organizer_id, role="attendee")):
        with pytest.raises(DashboardAccessDenied):
            get_event_dashboard(projection, actor, uuid4(), lambda _: organizer_id)
    assert projection.lookups == []


def test_failed_ownership_lookup_never_reads_projection():
    projection = Projection()
    def unavailable(_):
        raise RuntimeError("source unavailable")
    with pytest.raises(RuntimeError, match="source unavailable"):
        get_event_dashboard(projection, SimpleNamespace(user_id=uuid4(), role="organizer"), uuid4(), unavailable)
    assert projection.lookups == []


def test_only_admin_can_start_rebuild_or_fetch_sources():
    projection = Projection()
    calls = []
    def fetch():
        calls.append("fetch")
        return [{"event_id": "example"}]
    for role in ("attendee", "organizer"):
        with pytest.raises(DashboardAccessDenied):
            rebuild_projection(projection, SimpleNamespace(user_id=uuid4(), role=role), fetch)
    assert projection.rebuilds == 0 and calls == []
    admin = SimpleNamespace(user_id=uuid4(), role="administrator")
    assert rebuild_projection(projection, admin, fetch) == 1
    assert projection.rebuilds == 1 and calls == ["fetch"]
