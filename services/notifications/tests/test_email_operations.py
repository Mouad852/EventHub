from datetime import timedelta
from threading import Event, Thread
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import email_delivery
from app.email_operations import DeliveryConflict, EmailOperations
from app.main import app, email_operations
from app.security import Principal, current_user
from test_email_delivery import queued
from test_notifications import DB


def mark_review(message_id, status="REVIEW", stale=False):
    with psycopg.connect(DB) as conn:
        return conn.execute("""UPDATE notification_email_delivery SET status=%s,
            updated_at=clock_timestamp()-(CASE WHEN %s THEN interval '3 minutes' ELSE interval '0 seconds' END)
            WHERE message_id=%s RETURNING updated_at""", (status, stale, message_id)).fetchone()[0]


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


def test_review_endpoints_require_admin(client, queued):
    _, _, message_id = queued
    mark_review(message_id)
    url = "/admin/email-deliveries/review"
    assert client.get(url).status_code == 401
    for role in ("attendee", "organizer"):
        as_user(role)
        assert client.get(url).status_code == 403
        assert client.get(f"/admin/email-deliveries/{message_id}/history").status_code == 403
        assert client.post(f"/admin/email-deliveries/{message_id}/resolve", json={}).status_code == 403
    as_user("administrator")
    results = client.get(url).json()
    item = next(item for item in results if item["message_id"] == str(message_id))
    assert set(item) == {"message_id", "order_id", "kind", "provider", "status", "attempts", "updated_at"}
    assert item["provider"] == "ses"
    assert "recipient_email" not in item and "body" not in item
    assert client.get(url + "?limit=101").status_code == 422


def test_retry_requires_explicit_confirmation_and_audits_decision(client, queued):
    _, _, message_id = queued
    mark_review(message_id)
    admin = as_user("administrator")
    row = next(row for row in client.get("/admin/email-deliveries/review").json() if row["message_id"] == str(message_id))
    url = f"/admin/email-deliveries/{message_id}/resolve"
    body = {"action":"retry", "reason":"Provider confirmed no submission", "expected_updated_at":row["updated_at"]}
    assert client.post(url, json=body).status_code == 422
    body["confirmed_not_accepted"] = True
    response = client.post(url, json=body)
    assert response.status_code == 200 and response.json()["status"] == "PENDING"
    assert client.post(url, json=body).status_code == 409
    history = client.get(f"/admin/email-deliveries/{message_id}/history").json()
    assert len(history) == 1 and history[0]["administrator_id"] == str(admin.user_id)
    assert history[0]["action"] == "retry"


def test_mark_accepted_requires_provider_id_and_redaction_removes_audit(client, queued):
    repo, message, message_id = queued
    mark_review(message_id)
    as_user("administrator")
    row = next(row for row in client.get("/admin/email-deliveries/review").json() if row["message_id"] == str(message_id))
    body = {"action":"accepted", "reason":"Confirmed by provider", "expected_updated_at":row["updated_at"]}
    url = f"/admin/email-deliveries/{message_id}/resolve"
    assert client.post(url, json=body).status_code == 422
    body["provider_message_id"] = "provider-message-id"
    assert client.post(url, json=body).json()["status"] == "ACCEPTED"
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT provider_message_id FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone()[0] == "provider-message-id"
    repo.redact(message.order_id)
    assert client.get(f"/admin/email-deliveries/{message_id}/history").status_code == 404
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM notification_email_review_audit WHERE message_id=%s", (message_id,)).fetchone()


def test_stuck_submission_must_be_old_and_version_must_match(queued):
    _, _, message_id = queued
    ops = EmailOperations(DB)
    fresh = mark_review(message_id, "SENDING")
    with pytest.raises(DeliveryConflict):
        ops.resolve(message_id, uuid4(), "cancel", "Stop delivery", fresh)
    old = mark_review(message_id, "SENDING", stale=True)
    with pytest.raises(DeliveryConflict):
        ops.resolve(message_id, uuid4(), "cancel", "Stop delivery", old + timedelta(seconds=1))
    assert ops.resolve(message_id, uuid4(), "cancel", "Stop delivery", old)["status"] == "CANCELLED"


def test_review_cannot_race_an_inflight_provider_call(queued):
    _, _, message_id = queued
    started, release = Event(), Event()
    failures = []
    class Provider:
        def send(self, message):
            started.set()
            assert release.wait(6)
            return "provider-id"
    def worker():
        try:
            email_delivery.process_one(DB, Provider(), lambda _: "send")
        except Exception as exc:
            failures.append(exc)
    thread = Thread(target=worker); thread.start()
    try:
        assert started.wait(5)
        old = mark_review(message_id, "SENDING", stale=True)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            EmailOperations(DB).resolve(message_id, uuid4(), "cancel", "Stop delivery", old)
    finally:
        release.set(); thread.join(6)
    assert not failures
