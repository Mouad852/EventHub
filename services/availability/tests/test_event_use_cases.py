from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application import events
from app.application.event_access import EventAccessDenied


class FakeRepository:
    def __init__(self, organizer_id, status="DRAFT"):
        self.event = SimpleNamespace(
            event_id=uuid4(),
            organizer_id=organizer_id,
            status=status,
        )
        self.calls = []

    def get(self, event_id):
        assert event_id == self.event.event_id
        return self.event

    def create(self, organizer_id, **details):
        self.calls.append(("create", organizer_id, details))
        return self.event

    def update(self, event_id, **details):
        self.calls.append(("update", event_id, details))
        return self.event

    def transition(self, event_id, action):
        self.calls.append(("transition", event_id, action))
        return self.event

    def add_ticket_type(self, event_id, **details):
        self.calls.append(("add_ticket_type", event_id, details))
        return details

    def list_ticket_types(self, event_id):
        self.calls.append(("list_ticket_types", event_id))
        return [{"name": "General"}]

    def update_ticket_type(self, event_id, ticket_type_id, **details):
        self.calls.append(
            ("update_ticket_type", event_id, ticket_type_id, details)
        )
        return details


@pytest.fixture
def context():
    organizer_id = uuid4()
    repo = FakeRepository(organizer_id)

    owner = SimpleNamespace(user_id=organizer_id, role="organizer")
    other = SimpleNamespace(user_id=uuid4(), role="organizer")
    attendee = SimpleNamespace(user_id=uuid4(), role="attendee")
    admin = SimpleNamespace(user_id=uuid4(), role="administrator")

    return repo, owner, other, attendee, admin


def test_only_organizer_can_create_event(context):
    repo, owner, _, attendee, admin = context
    details = {"title": "Cloud Conference"}

    assert events.create(repo, owner, details) == repo.event
    assert repo.calls == [("create", owner.user_id, details)]

    for actor in (attendee, admin):
        with pytest.raises(EventAccessDenied):
            events.create(repo, actor, details)

    assert len(repo.calls) == 1


def test_unpublished_event_is_visible_only_to_manager(context):
    repo, owner, other, attendee, admin = context

    assert events.get_visible(repo, repo.event.event_id, owner) == repo.event
    assert events.get_visible(repo, repo.event.event_id, admin) == repo.event

    for actor in (other, attendee):
        with pytest.raises(EventAccessDenied):
            events.get_visible(repo, repo.event.event_id, actor)


def test_published_event_and_ticket_types_are_visible(context):
    repo, _, _, attendee, _ = context
    repo.event.status = "PUBLISHED"

    assert events.get_visible(repo, repo.event.event_id, attendee) == repo.event
    assert events.list_ticket_types(repo, repo.event.event_id, attendee) == [
        {"name": "General"}
    ]


def test_non_owner_cannot_change_event_or_ticket_types(context):
    repo, _, other, _, _ = context
    event_id = repo.event.event_id
    ticket_type_id = uuid4()

    operations = [
        lambda: events.update(repo, event_id, other, {"title": "Changed"}),
        lambda: events.add_ticket_type(repo, event_id, other, {"name": "VIP"}),
        lambda: events.update_ticket_type(
            repo,
            event_id,
            ticket_type_id,
            other,
            {"name": "VIP"},
        ),
    ]

    for operation in operations:
        with pytest.raises(EventAccessDenied):
            operation()

    assert repo.calls == []


def test_owner_can_update_event_and_ticket_types(context):
    repo, owner, _, _, _ = context
    event_id = repo.event.event_id
    ticket_type_id = uuid4()

    events.update(repo, event_id, owner, {"title": "Updated"})
    events.add_ticket_type(repo, event_id, owner, {"name": "General"})
    events.update_ticket_type(
        repo,
        event_id,
        ticket_type_id,
        owner,
        {"name": "VIP"},
    )

    assert [call[0] for call in repo.calls] == [
        "update",
        "add_ticket_type",
        "update_ticket_type",
    ]


def test_moderation_requires_administrator(context):
    repo, owner, _, _, admin = context
    event_id = repo.event.event_id

    for action in ("approve", "suspend", "remove"):
        with pytest.raises(EventAccessDenied):
            events.transition(repo, event_id, action, owner)

    assert repo.calls == []

    events.transition(repo, event_id, "approve", admin)

    assert repo.calls == [("transition", event_id, "approve")]


def test_submit_and_cancel_require_event_manager(context):
    repo, owner, other, _, _ = context
    event_id = repo.event.event_id

    for action in ("submit", "cancel"):
        with pytest.raises(EventAccessDenied):
            events.transition(repo, event_id, action, other)

    assert repo.calls == []

    events.transition(repo, event_id, "submit", owner)
    events.transition(repo, event_id, "cancel", owner)

    assert repo.calls == [
        ("transition", event_id, "submit"),
        ("transition", event_id, "cancel"),
    ]
