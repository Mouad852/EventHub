"""Email eligibility decisions using fixed data and an explicit clock."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.domain.email_eligibility import decide_message, decide_reminder


@pytest.fixture
def facts():
    user_id, event_id = uuid4(), uuid4()
    message = {"user_id": user_id, "event_id": event_id, "kind": "confirmation",
               "recipient_email": "Attendee@example.test"}
    order = {"attendee_id": str(user_id), "event_id": str(event_id), "status": "CONFIRMED"}
    user = {"email": "attendee@example.test", "blocked": False}
    return message, order, user


def test_confirmation_checks_ownership_identity_and_order_state(facts):
    message, order, user = facts
    assert decide_message(message, order, user) == "send"
    assert decide_message(message, {**order, "attendee_id": str(uuid4())}, user) == "review"
    assert decide_message(message, {**order, "event_id": str(uuid4())}, user) == "review"
    assert decide_message(message, order, {**user, "blocked": True}) == "cancel"
    assert decide_message(message, order, {**user, "email": "other@example.test"}) == "cancel"
    assert decide_message(message, {**order, "status": "CANCELLING"}, user) == "retry"
    assert decide_message(message, {**order, "status": "CANCELLED"}, user) == "cancel"


def test_cancellation_waits_for_cancelled_order(facts):
    message, order, user = facts
    message["kind"] = "cancellation"
    assert decide_message(message, order, user) == "retry"
    assert decide_message(message, {**order, "status": "CANCELLED"}, user) == "send"


def test_reminder_respects_event_status_and_exact_time_boundaries(facts):
    message, order, user = facts
    message["kind"] = "reminder"
    assert decide_message(message, order, user) == "check_reminder"
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    event = {"status": "PUBLISHED", "starts_at": (now + timedelta(hours=2)).isoformat()}
    assert decide_reminder(event, now) == "send"
    assert decide_reminder({**event, "starts_at": (now + timedelta(hours=24)).isoformat()}, now) == "send"
    assert decide_reminder({**event, "starts_at": (now + timedelta(hours=24, seconds=1)).isoformat()}, now) == "review"
    assert decide_reminder({**event, "starts_at": now.isoformat()}, now) == "cancel"
    assert decide_reminder({**event, "starts_at": "2030-01-01T01:00:00"}, now) == "review"
    for status in ("CANCELLED", "REMOVED"):
        assert decide_reminder({**event, "status": status}, now) == "cancel"
    assert decide_reminder({**event, "status": "SUSPENDED"}, now) == "retry"
