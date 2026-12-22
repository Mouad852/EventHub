from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from uuid import uuid4

import boto3
import psycopg
import pytest
from botocore.stub import Stubber

from app import email_delivery
from app.main import Message
from app.repository import NotificationRepository
from test_notifications import DB


@pytest.fixture
def queued(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "true")
    message = Message(message_key=str(uuid4()), order_id=uuid4(), user_id=uuid4(), event_id=uuid4(),
                      kind="confirmation", recipient_email="recipient@example.test", subject="Test", body="Body")
    repo = NotificationRepository(DB)
    repo.set_email_preference(message.user_id, True)
    repo.send(message)
    with psycopg.connect(DB) as conn:
        message_id = conn.execute("SELECT message_id FROM notification_messages WHERE order_id=%s", (message.order_id,)).fetchone()[0]
    yield repo, message, message_id
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (message.order_id,))
        conn.execute("DELETE FROM notification_cancellations WHERE order_id=%s", (message.order_id,))
        conn.execute("DELETE FROM notification_redactions WHERE order_id=%s", (message.order_id,))
        conn.execute("DELETE FROM notification_email_preferences WHERE user_id=%s", (message.user_id,))


def state(message_id):
    with psycopg.connect(DB) as conn:
        return conn.execute("SELECT status,attempts,provider_message_id FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone()


def test_acceptance_is_recorded_only_after_provider_returns(queued):
    _, _, message_id = queued
    class Provider:
        def send(self, message):
            assert state(message_id) == ("SENDING", 1, None)
            return "provider-id"
    assert email_delivery.process_one(DB, Provider(), lambda _: "send")
    assert state(message_id) == ("ACCEPTED", 1, "provider-id")
    assert not email_delivery.process_one(DB, Provider(), lambda _: "send")


def test_uncertain_provider_result_requires_review_and_is_not_retried(queued):
    _, _, message_id = queued
    class Provider:
        def send(self, message):
            raise TimeoutError("possible acceptance")
    email_delivery.process_one(DB, Provider(), lambda _: "send")
    assert state(message_id) == ("REVIEW", 1, None)
    assert not email_delivery.process_one(DB, Provider(), lambda _: "send")


def test_interrupted_submission_is_not_automatically_reclaimed(queued):
    _, _, message_id = queued
    with psycopg.connect(DB) as conn:
        conn.execute("""UPDATE notification_email_delivery SET status='SENDING', attempts=1,
            lease_until=clock_timestamp()-interval '1 hour' WHERE message_id=%s""", (message_id,))
    class NeverSend:
        def send(self, message):
            raise AssertionError("Uncertain submission must not be retried")
    assert not email_delivery.process_one(DB, NeverSend(), lambda _: "send")
    assert state(message_id) == ("SENDING", 1, None)


@pytest.mark.parametrize("action,expected", [("cancel", "CANCELLED"), ("retry", "PENDING"), ("review", "REVIEW")])
def test_eligibility_outcomes_prevent_submission(queued, action, expected):
    _, _, message_id = queued
    class NeverSend:
        def send(self, message):
            raise AssertionError("Must not send")
    email_delivery.process_one(DB, NeverSend(), lambda _: action)
    assert state(message_id) == (expected, 0, None)


def test_cancellation_blocks_queued_confirmation(queued):
    repo, message, message_id = queued
    repo.cancel(message.order_id)
    class NeverSend:
        def send(self, message):
            raise AssertionError("Must not send")
    email_delivery.process_one(DB, NeverSend(), lambda _: "send")
    assert state(message_id) == ("CANCELLED", 0, None)


def test_redaction_deletes_queued_delivery(queued):
    repo, message, message_id = queued
    repo.redact(message.order_id)
    assert state(message_id) is None
    assert not email_delivery.process_one(DB, object())


def test_stale_claim_cannot_submit(queued):
    _, _, message_id = queued
    class NeverSend:
        def send(self, message):
            raise AssertionError("Stale worker must not send")
    def lose_lease(message):
        with psycopg.connect(DB) as conn:
            conn.execute("UPDATE notification_email_delivery SET lease_token=%s WHERE message_id=%s", (uuid4(), message_id))
        return "send"
    email_delivery.process_one(DB, NeverSend(), lose_lease)
    assert state(message_id) == ("CLAIMED", 0, None)


def test_cancellation_waits_for_inflight_submission(queued):
    repo, message, message_id = queued
    started, release, cancelled = Event(), Event(), Event()
    failures = []
    class Provider:
        def send(self, message):
            started.set()
            assert release.wait(5)
            return "provider-id"
    def send():
        try:
            email_delivery.process_one(DB, Provider(), lambda _: "send")
        except Exception as exc:
            failures.append(exc)
    def cancel():
        try:
            repo.cancel(message.order_id)
            cancelled.set()
        except Exception as exc:
            failures.append(exc)
    worker = Thread(target=send); worker.start()
    assert started.wait(5)
    canceller = Thread(target=cancel); canceller.start()
    try:
        assert not cancelled.wait(.3)
    finally:
        release.set(); worker.join(5); canceller.join(5)
    assert not failures
    assert cancelled.is_set()
    assert state(message_id) == ("ACCEPTED", 1, "provider-id")


def test_ses_request_matches_sdk_without_sending_email():
    message_id = uuid4()
    client = boto3.client("sesv2", region_name="eu-west-3", aws_access_key_id="testing", aws_secret_access_key="testing")
    params = {"FromEmailAddress":"sender@example.test", "ConfigurationSetName":"eventhub-feedback", "Destination":{"ToAddresses":["recipient@example.test"]},
              "Content":{"Simple":{"Subject":{"Data":"Subject", "Charset":"UTF-8"},
                                   "Body":{"Text":{"Data":"Body", "Charset":"UTF-8"}}}},
              "EmailTags":[{"Name":"eventhub_message_id", "Value":str(message_id)}]}
    with Stubber(client) as stubber:
        stubber.add_response("send_email", {"MessageId":"accepted-id"}, params)
        assert email_delivery.SesProvider(client, "sender@example.test", "eventhub-feedback").send({"message_id":message_id,
            "recipient_email":"recipient@example.test", "subject":"Subject", "body":"Body"}) == "accepted-id"
        stubber.assert_no_pending_responses()


def test_eligibility_rechecks_identity_order_and_reminder(monkeypatch):
    order_id, user_id, event_id = uuid4(), uuid4(), uuid4()
    message = {"order_id":order_id, "user_id":user_id, "event_id":event_id, "kind":"reminder", "recipient_email":"test@example.test"}
    responses = {"ORDERS":{"status":"CONFIRMED", "attendee_id":str(user_id), "event_id":str(event_id)},
                 "IDENTITY":{"email":"test@example.test", "blocked":False},
                 "AVAILABILITY":{"status":"PUBLISHED", "starts_at":(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()}}
    monkeypatch.setattr(email_delivery, "request", lambda service, path: responses[service])
    assert email_delivery.eligibility(message) == "send"
    responses["ORDERS"]["status"] = "CANCELLING"
    assert email_delivery.eligibility(message) == "retry"
    responses["ORDERS"]["status"] = "CONFIRMED"
    responses["IDENTITY"]["blocked"] = True
    assert email_delivery.eligibility(message) == "cancel"


def test_eligibility_sends_malformed_identity_to_review(monkeypatch):
    user_id, event_id = uuid4(), uuid4()
    message = {"order_id": uuid4(), "user_id": user_id, "event_id": event_id,
               "kind": "confirmation", "recipient_email": "test@example.test"}
    responses = {"ORDERS": {"status": "CONFIRMED", "attendee_id": str(user_id), "event_id": str(event_id)},
                 "IDENTITY": {"email": None, "blocked": False}}
    monkeypatch.setattr(email_delivery, "request", lambda service, path: responses[service])
    assert email_delivery.eligibility(message) == "review"
