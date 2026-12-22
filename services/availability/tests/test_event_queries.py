from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application import events
from app.application.event_access import EventAccessDenied


class FakeRepository:
    def __init__(self):
        self.calls = []

    def search(
        self,
        keyword,
        city,
        category,
        date_from,
        date_to,
        limit,
        offset,
    ):
        self.calls.append(
            (
                "search",
                keyword,
                city,
                category,
                date_from,
                date_to,
                limit,
                offset,
            )
        )
        return ["matching event"]

    def list_managed(self, organizer_id, status, limit, offset):
        self.calls.append(
            ("list_managed", organizer_id, status, limit, offset)
        )
        return ["managed event"]


def test_search_passes_filters_and_pagination_to_repository():
    repo = FakeRepository()
    start = datetime.now(timezone.utc)
    end = start + timedelta(days=7)

    result = events.search(
        repo,
        "cloud",
        "Rabat",
        "Workshop",
        start,
        end,
        20,
        10,
    )

    assert result == ["matching event"]
    assert repo.calls == [
        ("search", "cloud", "Rabat", "Workshop", start, end, 20, 10)
    ]


def test_invalid_search_is_rejected_before_repository_access():
    repo = FakeRepository()
    now = datetime.now(timezone.utc)

    invalid_queries = [
        (None, None, 0, 0),
        (None, None, 101, 0),
        (None, None, 10, -1),
        (now, now, 10, 0),
        (now, now - timedelta(days=1), 10, 0),
    ]

    for date_from, date_to, limit, offset in invalid_queries:
        with pytest.raises(events.InvalidEventQuery):
            events.search(
                repo,
                None,
                None,
                None,
                date_from,
                date_to,
                limit,
                offset,
            )

    assert repo.calls == []


def test_organizer_list_is_scoped_to_the_organizer():
    repo = FakeRepository()
    organizer = SimpleNamespace(user_id=uuid4(), role="organizer")

    result = events.list_organizer_events(repo, organizer, 25, 5)

    assert result == ["managed event"]
    assert repo.calls == [
        ("list_managed", organizer.user_id, None, 25, 5)
    ]


def test_admin_list_can_filter_status_without_organizer_scope():
    repo = FakeRepository()
    admin = SimpleNamespace(user_id=uuid4(), role="administrator")

    result = events.list_admin_events(repo, admin, "PENDING", 50, 0)

    assert result == ["managed event"]
    assert repo.calls == [
        ("list_managed", None, "PENDING", 50, 0)
    ]


def test_list_roles_and_pagination_are_checked_before_repository_access():
    repo = FakeRepository()
    organizer = SimpleNamespace(user_id=uuid4(), role="organizer")
    attendee = SimpleNamespace(user_id=uuid4(), role="attendee")
    admin = SimpleNamespace(user_id=uuid4(), role="administrator")

    with pytest.raises(EventAccessDenied):
        events.list_organizer_events(repo, attendee, 50, 0)

    with pytest.raises(EventAccessDenied):
        events.list_admin_events(repo, organizer, None, 50, 0)

    for limit, offset in ((0, 0), (101, 0), (10, -1)):
        with pytest.raises(events.InvalidEventQuery):
            events.list_organizer_events(repo, organizer, limit, offset)

        with pytest.raises(events.InvalidEventQuery):
            events.list_admin_events(repo, admin, None, limit, offset)

    assert repo.calls == []
