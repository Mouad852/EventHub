"""Local email simulation, isolation, opt-in and redaction."""
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import email_delivery, email_feedback
from app.email_operations import EmailOperations
from app.main import Message, app, repository
from app.repository import NotificationRepository
from app.security import Principal, current_user
from test_email_feedback import ACCOUNT, CONFIG, TOPIC, event
from test_notifications import DB


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "true")
    monkeypatch.setenv("NOTIFICATION_EMAIL_MODE", "simulated")
    repo, user_id, order_id = NotificationRepository(DB), uuid4(), uuid4()
    message = Message(message_key=str(uuid4()), order_id=order_id, user_id=user_id, event_id=uuid4(),
                      kind="confirmation", recipient_email="recipient@example.test", subject="Test", body="Body")
    yield repo, message
    app.dependency_overrides.clear()
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM notification_messages WHERE user_id=%s", (user_id,))
        conn.execute("DELETE FROM notification_email_preferences WHERE user_id=%s", (user_id,))
        conn.execute("DELETE FROM notification_redactions WHERE order_id=%s", (order_id,))
        conn.execute("DELETE FROM notification_cancellations WHERE order_id=%s", (order_id,))


def test_opted_in_simulation_captures_once_and_is_private(context):
    repo, message = context
    repo.set_email_preference(message.user_id, True)
    assert repo.send(message)["status"] == "sent"
    provider = email_delivery.SimulatedProvider(DB)
    assert email_delivery.process_one(DB, provider, lambda _: "send", provider_name="simulated")
    assert not email_delivery.process_one(DB, provider, lambda _: "send", provider_name="simulated")
    captured = repo.simulated_emails(message.user_id)
    assert len(captured) == 1 and captured[0]["recipient_email"] == message.recipient_email
    assert repo.simulated_emails(uuid4()) == []
    app.dependency_overrides[repository] = lambda: repo
    with TestClient(app) as client:
        app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
        assert client.get("/simulated-emails").json() == []
        app.dependency_overrides[current_user] = lambda: Principal(message.user_id, "attendee")
        assert len(client.get("/simulated-emails").json()) == 1
    with psycopg.connect(DB) as conn:
        row = conn.execute("""SELECT d.provider,d.status,d.provider_message_id FROM notification_email_delivery d
            JOIN notification_messages m USING(message_id) WHERE m.order_id=%s""", (message.order_id,)).fetchone()
    assert row[0:2] == ("simulated", "ACCEPTED") and row[2].startswith("simulated:")
    assert provider.send({"message_id": captured[0]["message_id"]}) == row[2]
    assert len(repo.simulated_emails(message.user_id)) == 1
    repo.redact(message.order_id)
    assert repo.simulated_emails(message.user_id) == []


def test_simulator_never_claims_legacy_ses_work(context, monkeypatch):
    repo, message = context
    repo.set_email_preference(message.user_id, True)
    monkeypatch.setenv("NOTIFICATION_EMAIL_MODE", "ses")
    repo.send(message)
    assert not email_delivery.process_one(DB, email_delivery.SimulatedProvider(DB), lambda _: "send", provider_name="simulated")
    with psycopg.connect(DB) as conn:
        assert conn.execute("""SELECT d.provider,d.status FROM notification_email_delivery d
            JOIN notification_messages m USING(message_id) WHERE m.order_id=%s""", (message.order_id,)).fetchone() == ("ses", "PENDING")


def test_ses_worker_never_claims_simulated_work(context):
    repo, message = context
    repo.set_email_preference(message.user_id, True)
    repo.send(message)
    class NeverSend:
        def send(self, _):
            raise AssertionError("SES worker must not send simulated jobs")
    assert not email_delivery.process_one(DB, NeverSend(), lambda _: "send", provider_name="ses")
    with psycopg.connect(DB) as conn:
        assert conn.execute("""SELECT d.provider,d.status FROM notification_email_delivery d
            JOIN notification_messages m USING(message_id) WHERE m.order_id=%s""", (message.order_id,)).fetchone() == ("simulated", "PENDING")


def test_opt_out_prevents_simulation_and_endpoint_requires_owner(context):
    repo, message = context
    repo.send(message)
    assert repo.simulated_emails(message.user_id) == []
    app.dependency_overrides[repository] = lambda: repo
    with TestClient(app) as client:
        assert client.get("/simulated-emails").status_code == 401
        app.dependency_overrides[current_user] = lambda: Principal(message.user_id, "attendee")
        response = client.get("/simulated-emails")
        assert response.status_code == 200 and response.json() == []
        assert response.headers["cache-control"] == "no-store"


def test_ses_feedback_does_not_apply_to_simulated_delivery(context):
    repo, message = context
    repo.set_email_preference(message.user_id, True)
    repo.send(message)
    assert email_delivery.process_one(DB, email_delivery.SimulatedProvider(DB), lambda _: "send", provider_name="simulated")
    message_id = repo.simulated_emails(message.user_id)[0]["message_id"]
    body = event(message_id, kind="Complaint", provider_id=f"simulated:{message_id}")
    assert email_feedback.process(DB, body, TOPIC, ACCOUNT, CONFIG) == "unmatched"
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM notification_email_suppression WHERE user_id=%s", (message.user_id,)).fetchone()


def test_review_list_identifies_simulated_provider(context):
    repo, message = context
    repo.set_email_preference(message.user_id, True)
    repo.send(message)
    with psycopg.connect(DB) as conn:
        conn.execute("""UPDATE notification_email_delivery d SET status='REVIEW'
            FROM notification_messages m WHERE m.message_id=d.message_id AND m.order_id=%s""", (message.order_id,))
    item = next(item for item in EmailOperations(DB).list_review(100, 0) if item["order_id"] == message.order_id)
    assert item["provider"] == "simulated"
    assert "recipient_email" not in item and "body" not in item


def test_disabled_simulator_does_not_claim_pending_jobs(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_MODE", "simulated")
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "false")
    monkeypatch.setenv("NOTIFICATIONS_DATABASE_URL", DB)
    def unexpected(*_args, **_kwargs):
        raise AssertionError("Disabled simulator must not claim jobs")
    def stop(_seconds):
        raise StopIteration
    monkeypatch.setattr(email_delivery, "process_one", unexpected)
    monkeypatch.setattr(email_delivery.time, "sleep", stop)
    with pytest.raises(StopIteration):
        email_delivery.main()


def test_enabled_simulator_runs_only_simulated_jobs(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_MODE", "simulated")
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "true")
    monkeypatch.setenv("NOTIFICATIONS_DATABASE_URL", DB)
    calls = []
    def process(url, provider, **kwargs):
        calls.append((url, type(provider), kwargs["provider_name"]))
        raise StopIteration
    monkeypatch.setattr(email_delivery, "process_one", process)
    with pytest.raises(StopIteration):
        email_delivery.main()
    assert calls == [(DB, email_delivery.SimulatedProvider, "simulated")]
