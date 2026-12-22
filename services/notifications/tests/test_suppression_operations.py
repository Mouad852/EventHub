from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import email_delivery, email_feedback
from app.email_locks import USER_LOCK_NAMESPACE, user_lock_key
from app.email_operations import EmailOperations
from app.main import app, email_operations
from app.security import Principal, current_user
from test_email_delivery import queued
from test_email_feedback import ACCOUNT, CONFIG, TOPIC, event, set_delivery
from test_notifications import DB


@pytest.fixture
def suppressed_user():
    user_id = uuid4()
    with psycopg.connect(DB) as conn:
        conn.execute("INSERT INTO notification_email_suppression(user_id,reason) VALUES (%s,'complaint')", (user_id,))
    yield user_id
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (user_id,))
        conn.execute("DELETE FROM notification_email_suppression_audit WHERE user_id=%s", (user_id,))


@pytest.fixture
def client():
    app.dependency_overrides[email_operations] = lambda: EmailOperations(DB)
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def as_user(role):
    principal = Principal(uuid4(), role)
    app.dependency_overrides[current_user] = lambda: principal
    return principal


def version(user_id):
    with psycopg.connect(DB) as conn:
        return conn.execute("SELECT version FROM notification_email_suppression WHERE user_id=%s", (user_id,)).fetchone()[0]


def test_only_administrators_can_inspect_or_clear_suppression(client, suppressed_user):
    path = "/admin/email-suppressions"
    assert client.get(path).status_code == 401
    body = {"reason":"Verified address", "expected_version":str(version(suppressed_user)), "confirmed_recipient_safe":True}
    for role in ("attendee", "organizer"):
        as_user(role)
        assert client.get(path).status_code == 403
        assert client.post(f"{path}/{suppressed_user}/clear", json=body).status_code == 403
        assert client.get(f"{path}/{suppressed_user}/history").status_code == 403
    as_user("administrator")
    rows = client.get(path).json()
    row = next(row for row in rows if row["user_id"] == str(suppressed_user))
    assert set(row) == {"user_id", "reason", "version", "created_at", "updated_at"}
    assert client.get(path + "?limit=101").status_code == 422


def test_clear_requires_confirmation_and_creates_audit(client, suppressed_user):
    admin = as_user("administrator")
    current = version(suppressed_user)
    path = f"/admin/email-suppressions/{suppressed_user}/clear"
    body = {"reason":"Address reviewed", "expected_version":str(current), "confirmed_recipient_safe":False}
    assert client.post(path, json=body).status_code == 422
    body["confirmed_recipient_safe"] = "true"
    assert client.post(path, json=body).status_code == 422
    body["confirmed_recipient_safe"] = True
    assert client.post(path, json=body).json()["status"] == "cleared"
    assert client.post(path, json=body).status_code == 404
    history = client.get(f"/admin/email-suppressions/{suppressed_user}/history").json()
    assert len(history) == 1
    assert history[0]["administrator_id"] == str(admin.user_id)
    assert history[0]["previous_reason"] == "complaint" and history[0]["previous_version"] == str(current)


def test_old_version_cannot_clear_recreated_suppression(client, suppressed_user):
    as_user("administrator")
    old = version(suppressed_user)
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (suppressed_user,))
        conn.execute("INSERT INTO notification_email_suppression(user_id,reason) VALUES (%s,'permanent_bounce')", (suppressed_user,))
    assert version(suppressed_user) != old
    body = {"reason":"Reviewed", "expected_version":str(old), "confirmed_recipient_safe":True}
    assert client.post(f"/admin/email-suppressions/{suppressed_user}/clear", json=body).status_code == 409
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM notification_email_suppression_audit WHERE user_id=%s", (suppressed_user,)).fetchone()


def test_each_new_complaint_rotates_suppression_version(queued):
    _, message, message_id = queued
    set_delivery(message_id)
    try:
        assert email_feedback.process(DB, event(message_id, "Complaint"), TOPIC, ACCOUNT, CONFIG) == "recorded"
        first = version(message.user_id)
        assert email_feedback.process(DB, event(message_id, "Complaint"), TOPIC, ACCOUNT, CONFIG) == "recorded"
        assert version(message.user_id) != first
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (message.user_id,))


def test_clear_waits_for_inflight_suppression_update(suppressed_user):
    current = version(suppressed_user)
    with psycopg.connect(DB) as blocker:
        blocker.execute("SELECT pg_advisory_xact_lock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(suppressed_user)))
        with pytest.raises(psycopg.errors.LockNotAvailable):
            EmailOperations(DB).clear_suppression(suppressed_user, uuid4(), current, "Reviewed", True)
    assert version(suppressed_user) == current


def test_clearing_suppression_does_not_requeue_cancelled_messages(queued):
    _, message, message_id = queued
    with psycopg.connect(DB) as conn:
        current = conn.execute("INSERT INTO notification_email_suppression(user_id,reason) VALUES (%s,'complaint') RETURNING version", (message.user_id,)).fetchone()[0]
    class NeverSend:
        def send(self, message):
            raise AssertionError("Must not send")
    try:
        assert email_delivery.process_one(DB, NeverSend(), lambda _: "send")
        EmailOperations(DB).clear_suppression(message.user_id, uuid4(), current, "Reviewed", True)
        assert not email_delivery.process_one(DB, NeverSend(), lambda _: "send")
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT status FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone()[0] == "CANCELLED"
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (message.user_id,))
            conn.execute("DELETE FROM notification_email_suppression_audit WHERE user_id=%s", (message.user_id,))
