import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import psycopg
import pytest
from app.main import Message, Reminder
from app.repository import NotificationRepository
from app import function
from app import reconciliation_worker

DB = os.getenv("NOTIFICATIONS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5438/eventhub_notifications_test")

@pytest.fixture
def values():
    order, user, event = uuid4(), uuid4(), uuid4()
    yield order, user, event
    with psycopg.connect(DB) as conn:
        for table in ("notification_messages", "notification_reminders", "notification_cancellations", "notification_redactions"):
            conn.execute(f"DELETE FROM {table} WHERE order_id=%s", (order,))

def message(values, kind="confirmation"):
    order, user, event = values
    return Message(message_key=f"{kind}:{order}",order_id=order,user_id=user,event_id=event,kind=kind,recipient_email="test@example.test",subject="Test",body="Test")

def reminder(values):
    order, user, event = values
    now = datetime.now(timezone.utc)
    return Reminder(order_id=order,user_id=user,event_id=event,due_at=now-timedelta(minutes=1),event_starts_at=now+timedelta(hours=1))

def test_duplicate_and_private_messages(values):
    repo = NotificationRepository(DB)
    assert repo.send(message(values))["status"] == "sent"
    assert repo.send(message(values))["status"] == "duplicate"
    assert len(repo.messages(values[1])) == 1
    assert repo.messages(uuid4()) == []

def test_cancellation_blocks_late_confirmation_and_reminder(values):
    repo = NotificationRepository(DB)
    repo.cancel(values[0])
    assert repo.send(message(values))["status"] == "cancelled"
    assert repo.schedule(reminder(values))["status"] == "cancelled"
    assert repo.send(message(values, "cancellation"))["status"] == "sent"

def test_redaction_prevents_late_deliveries(values):
    repo = NotificationRepository(DB)
    repo.send(message(values))
    repo.schedule(reminder(values))
    repo.redact(values[0])
    assert repo.messages(values[1]) == []
    assert repo.send(message(values))["status"] == "redacted"
    assert repo.schedule(reminder(values))["status"] == "cancelled"

def test_cancel_during_reminder_lease_cannot_mark_sent(values):
    repo = NotificationRepository(DB)
    repo.schedule(reminder(values))
    order, token = repo.claim()
    assert order == values[0]
    repo.cancel(order)
    repo.finish(order, token, "sent")
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM notification_reminders WHERE order_id=%s", (order,)).fetchone()[0] == "CANCELLED"

def test_confirmation_is_retried_while_cancelling(monkeypatch, values):
    def fake(service, path, data=None):
        return {"status": "CANCELLING"}
    monkeypatch.setattr(function, "request", fake)
    with pytest.raises(function.Retry):
        function.handler({"event_type":"OrderConfirmed", "entity_id":str(values[0])})

def test_failed_payment_does_not_send_cancellation(monkeypatch, values):
    def fail(*args, **kwargs):
        raise AssertionError("Unexpected external request")
    monkeypatch.setattr(function, "request", fail)
    assert function.handler({"event_type":"OrderCancelled", "entity_id":str(values[0]), "payload":{"reason":"payment_declined"}}) == "ignored"

@pytest.mark.parametrize("reason", ["ticket_issuance_failed", "allocation_commit_failed"])
def test_compensation_notifies_attendee(monkeypatch, values, reason):
    calls = []
    def fake(service, path, data=None):
        calls.append((service, path, data))
        if service == "ORDERS":
            return {"status":"CANCELLED", "attendee_id":str(values[1]), "event_id":str(values[2])}
        if service == "AVAILABILITY":
            return {"title":"Event", "starts_at":(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()}
        if service == "IDENTITY":
            return {"email":"test@example.test"}
        return {"status":"sent"}
    monkeypatch.setattr(function, "request", fake)
    assert function.handler({"event_type":"OrderCancelled", "entity_id":str(values[0]), "payload":{"reason":reason}}) == "sent"
    assert calls[-1][2]["kind"] == "cancellation"

def test_rescheduled_event_defers_reminder(monkeypatch, values):
    calls = []
    def fake(service, path, data=None):
        calls.append((service, path, data))
        if service == "ORDERS":
            return {"status":"CONFIRMED", "attendee_id":str(values[1]), "event_id":str(values[2])}
        if service == "AVAILABILITY":
            return {"status":"PUBLISHED", "title":"Event", "starts_at":(datetime.now(timezone.utc)+timedelta(days=3)).isoformat()}
        if service == "IDENTITY":
            return {"email":"test@example.test"}
        return {"status":"scheduled"}
    monkeypatch.setattr(function, "request", fake)
    assert function.handler({"event_type":"ReminderDue", "entity_id":str(values[0])}) == "deferred"
    assert calls[-1][1] == "/internal/reminders"

def test_reconciliation_moves_due_time_earlier(monkeypatch, values):
    repo = NotificationRepository(DB)
    repo.schedule(reminder(values))
    start = datetime.now(timezone.utc)+timedelta(hours=8)
    monkeypatch.setattr(reconciliation_worker, "request", lambda *args: {"starts_at":start.isoformat()})
    assert reconciliation_worker.reconcile_one(repo)
    with psycopg.connect(DB) as conn:
        due, stored_start = conn.execute("SELECT due_at,event_starts_at FROM notification_reminders WHERE order_id=%s", (values[0],)).fetchone()
    assert stored_start == start
    assert due == start-timedelta(hours=24)

def test_reconciliation_outage_preserves_pending_reminder(monkeypatch, values):
    repo = NotificationRepository(DB)
    repo.schedule(reminder(values))
    def unavailable(*args):
        raise function.Retry()
    monkeypatch.setattr(reconciliation_worker, "request", unavailable)
    assert reconciliation_worker.reconcile_one(repo)
    with psycopg.connect(DB) as conn:
        status, token = conn.execute("SELECT status,reconcile_token FROM notification_reminders WHERE order_id=%s", (values[0],)).fetchone()
    assert status == "PENDING"
    assert token is None

def test_stale_reconciliation_does_not_revive_cancelled_reminder(values):
    repo = NotificationRepository(DB)
    repo.schedule(reminder(values))
    order, _, token = repo.claim_reconciliation()
    repo.cancel(order)
    repo.finish_reconciliation(order, token, datetime.now(timezone.utc)+timedelta(hours=4))
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM notification_reminders WHERE order_id=%s", (order,)).fetchone()[0] == "CANCELLED"

def test_suspended_event_reminder_is_retried(monkeypatch, values):
    def fake(service, path, data=None):
        if service == "ORDERS":
            return {"status":"CONFIRMED", "attendee_id":str(values[1]), "event_id":str(values[2])}
        if service == "AVAILABILITY":
            return {"status":"SUSPENDED", "starts_at":(datetime.now(timezone.utc)+timedelta(hours=3)).isoformat()}
        return {"email":"test@example.test"}
    monkeypatch.setattr(function, "request", fake)
    with pytest.raises(function.Retry):
        function.handler({"event_type":"ReminderDue", "entity_id":str(values[0])})
