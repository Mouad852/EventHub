"""Notification decisions without HTTP, database, broker or clock access."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.domain.message_planning import (
    assess_order, assess_reminder, classify_event, message_data, reminder_data,
)


def test_only_supported_cancellation_reasons_create_messages():
    assert classify_event("OrderRedacted", {}) == "redact"
    assert classify_event("OrderConfirmed", {}) == "process"
    assert classify_event("OrderCancelled", {"reason": "payment_declined"}) == "ignore"
    for reason in ("attendee_cancellation", "event_cancelled", "ticket_issuance_failed", "allocation_commit_failed"):
        assert classify_event("OrderCancelled", {"reason": reason}) == "process"
    assert classify_event("UnrelatedEvent", {}) == "ignore"


def test_cancelling_order_defers_confirmation_and_reminder():
    for event_type in ("OrderConfirmed", "ReminderDue"):
        assert assess_order(event_type, "CANCELLING") == "retry"
        assert assess_order(event_type, "CONFIRMED") == "continue"
        assert assess_order(event_type, "CANCELLED") == "ignore"
    assert assess_order("OrderCancelled", "CANCELLED") == "continue"


def test_reminder_time_and_status_boundaries():
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert assess_reminder("PUBLISHED", now, now) == "ignore"
    assert assess_reminder("CANCELLED", now + timedelta(hours=1), now) == "ignore"
    assert assess_reminder("REMOVED", now + timedelta(hours=1), now) == "ignore"
    assert assess_reminder("SUSPENDED", now + timedelta(hours=1), now) == "retry"
    assert assess_reminder("PUBLISHED", now + timedelta(hours=24), now) == "send"
    assert assess_reminder("PUBLISHED", now + timedelta(hours=24, seconds=1), now) == "defer"


def test_message_keys_are_stable_and_reminder_tracks_start_time():
    order_id, user_id, event_id = str(uuid4()), str(uuid4()), str(uuid4())
    starts = datetime(2030, 1, 3, tzinfo=timezone.utc)
    order, event, user = {"attendee_id": user_id, "event_id": event_id}, {"title": "Workshop"}, {"email": "attendee@example.test"}
    message = message_data("OrderConfirmed", order_id, order, event, user, starts)
    assert message["message_key"] == f"confirmation:{order_id}"
    assert message["recipient_email"] == user["email"]
    reminder = reminder_data(order_id, order, starts)
    assert datetime.fromisoformat(reminder["due_at"]) == starts - timedelta(hours=24)
    assert datetime.fromisoformat(reminder["event_starts_at"]) == starts
