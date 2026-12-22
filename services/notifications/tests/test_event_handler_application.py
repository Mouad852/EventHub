from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.event_handler import Missing, Retry, handle_event


def test_unknown_event_does_not_call_any_services():
    assert handle_event({"event_type": "PaymentStarted", "entity_id": str(uuid4())}, object()) == "ignored"


def test_missing_order_is_ignored_without_sending():
    def missing(order_id): raise Missing()
    assert handle_event({"event_type": "OrderConfirmed", "entity_id": str(uuid4())}, SimpleNamespace(get_order=missing)) == "ignored"


def test_cancelling_order_requires_retry_before_sending():
    def cancelling(order_id): return {"status": "CANCELLING"}
    with pytest.raises(Retry):
        handle_event({"event_type": "OrderConfirmed", "entity_id": str(uuid4())}, SimpleNamespace(get_order=cancelling))


def test_confirmation_sends_message_and_schedules_reminder():
    order_id, user_id, event_id = (str(uuid4()) for _ in range(3))
    calls = []
    def send(data):
        calls.append(("message", data))
        return {"status": "sent"}
    def schedule(data):
        calls.append(("reminder", data))
        return {"status": "scheduled"}
    services = SimpleNamespace(
        get_order=lambda _: {"status": "CONFIRMED", "attendee_id": user_id, "event_id": event_id},
        get_event=lambda _: {"title": "Test", "starts_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()},
        get_user=lambda _: {"email": "synthetic@example.test"}, send_message=send, schedule_reminder=schedule,
    )
    assert handle_event({"event_type": "OrderConfirmed", "entity_id": order_id}, services) == "sent"
    assert [name for name, _ in calls] == ["message", "reminder"]
    assert calls[0][1]["kind"] == "confirmation" and calls[1][1]["order_id"] == order_id
