import json
from threading import Event, Thread
from uuid import uuid4

import boto3
import psycopg
import pytest
from botocore.stub import Stubber
from fastapi.testclient import TestClient

from app import email_delivery, email_feedback
from app.email_locks import USER_LOCK_NAMESPACE, user_lock_key
from app.email_operations import EmailOperations
from app.main import Message, app, email_operations
from app.security import Principal, current_user
from test_email_delivery import queued
from test_notifications import DB

TOPIC = "arn:aws:sns:eu-west-3:123456789012:feedback"
ACCOUNT = "123456789012"
CONFIG = "eventhub-feedback"


def event(message_id, kind="Delivery", bounce_type=None, sns_id=None, provider_id="ses-message-id"):
    payload = {"eventType":kind, "mail":{"sendingAccountId":ACCOUNT, "messageId":provider_id,
        "tags":{"ses:configuration-set":[CONFIG], "eventhub_message_id":[str(message_id)]},
        "destination":["private@example.test"]}}
    if kind == "Bounce":
        payload["bounce"] = {"bounceType":bounce_type, "bouncedRecipients":[{"emailAddress":"private@example.test"}]}
    return json.dumps({"Type":"Notification", "TopicArn":TOPIC, "MessageId":str(sns_id or uuid4()), "Message":json.dumps(payload)})


def set_delivery(message_id, status="ACCEPTED", provider_id="ses-message-id"):
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE notification_email_delivery SET status=%s,attempts=1,provider_message_id=%s WHERE message_id=%s",
                     (status, provider_id, message_id))


def process(body):
    return email_feedback.process(DB, body, TOPIC, ACCOUNT, CONFIG)


def test_delivery_feedback_is_idempotent_and_admin_visible(queued):
    _, _, message_id = queued
    set_delivery(message_id)
    body = event(message_id)
    assert process(body) == "recorded"
    assert process(body) == "duplicate"
    with psycopg.connect(DB) as conn:
        row = conn.execute("SELECT event_type,bounce_type FROM notification_email_feedback WHERE message_id=%s", (message_id,)).fetchall()
        assert row == [("Delivery", None)]
    app.dependency_overrides[email_operations] = lambda: EmailOperations(DB)
    try:
        with TestClient(app) as client:
            path = f"/admin/email-deliveries/{message_id}/events"
            app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
            assert client.get(path).status_code == 403
            app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "administrator")
            feedback = client.get(path).json()
            assert len(feedback) == 1 and feedback[0]["event_type"] == "Delivery"
            assert set(feedback[0]) == {"event_type", "bounce_type", "received_at"}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("kind,bounce_type,expected", [("Bounce","Permanent","permanent_bounce"), ("Complaint",None,"complaint")])
def test_permanent_bounce_or_complaint_suppresses_future_messages(queued, kind, bounce_type, expected):
    repo, message, message_id = queued
    set_delivery(message_id)
    other = Message(message_key=str(uuid4()), order_id=uuid4(), user_id=message.user_id, event_id=uuid4(),
                    kind="confirmation", recipient_email="recipient@example.test", subject="Other", body="Body")
    try:
        assert process(event(message_id, kind, bounce_type)) == "recorded"
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT reason FROM notification_email_suppression WHERE user_id=%s", (message.user_id,)).fetchone()[0] == expected
        repo.send(other)
        class NeverSend:
            def send(self, message):
                raise AssertionError("Suppressed user must not receive email")
        assert email_delivery.process_one(DB, NeverSend(), lambda _: "send")
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT d.status FROM notification_email_delivery d JOIN notification_messages m USING(message_id) WHERE m.order_id=%s", (other.order_id,)).fetchone()[0] == "CANCELLED"
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (other.order_id,))
            conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (message.user_id,))


def test_transient_bounce_is_recorded_without_suppression(queued):
    _, message, message_id = queued
    set_delivery(message_id)
    assert process(event(message_id, "Bounce", "Transient")) == "recorded"
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM notification_email_suppression WHERE user_id=%s", (message.user_id,)).fetchone()


def test_submission_waits_for_concurrent_suppression_update(queued):
    _, message, message_id = queued
    finished, errors = Event(), []
    class NeverSend:
        def send(self, message):
            raise AssertionError("Suppressed user must not receive email")
    def worker():
        try:
            email_delivery.process_one(DB, NeverSend(), lambda _: "send")
        except Exception as exc:
            errors.append(exc)
        finally:
            finished.set()
    thread = None
    try:
        with psycopg.connect(DB, autocommit=True) as conn:
            conn.execute("SELECT pg_advisory_lock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(message.user_id)))
            thread = Thread(target=worker); thread.start()
            assert not finished.wait(.3)
            conn.execute("INSERT INTO notification_email_suppression(user_id,reason) VALUES (%s,'complaint')", (message.user_id,))
            conn.execute("SELECT pg_advisory_unlock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(message.user_id)))
        thread.join(5)
        assert finished.is_set() and not errors
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT status FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone()[0] == "CANCELLED"
    finally:
        if thread is not None:
            thread.join(5)
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (message.user_id,))


def test_feedback_resolves_uncertain_acceptance_and_stops_queued_retry(queued):
    _, _, message_id = queued
    set_delivery(message_id, "REVIEW", None)
    assert process(event(message_id)) == "recorded"
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status,provider_message_id FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone() == ("ACCEPTED", "ses-message-id")
        conn.execute("UPDATE notification_email_delivery SET status='PENDING',provider_message_id=NULL WHERE message_id=%s", (message_id,))
    assert process(event(message_id)) == "recorded"
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status,provider_message_id FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone() == ("REVIEW", "ses-message-id")


def test_untrusted_or_mismatched_feedback_is_rejected(queued):
    _, _, message_id = queued
    set_delivery(message_id)
    body = event(message_id)
    with pytest.raises(ValueError):
        email_feedback.process(DB, body, "arn:wrong", ACCOUNT, CONFIG)
    with pytest.raises(ValueError):
        email_feedback.process(DB, body, TOPIC, "000000000000", CONFIG)
    with pytest.raises(ValueError):
        email_feedback.process(DB, body, TOPIC, ACCOUNT, "wrong")
    with pytest.raises(ValueError):
        process(event(message_id, provider_id="different"))
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM notification_email_feedback WHERE message_id=%s", (message_id,)).fetchone()


def test_sqs_acknowledges_only_correlated_success(queued):
    _, _, message_id = queued
    set_delivery(message_id)
    sqs = boto3.client("sqs", region_name="eu-west-3", aws_access_key_id="testing", aws_secret_access_key="testing")
    queue = "https://sqs.eu-west-3.amazonaws.com/123456789012/eventhub"
    receive = {"QueueUrl":queue, "MaxNumberOfMessages":1, "WaitTimeSeconds":20, "VisibilityTimeout":60}
    with Stubber(sqs) as stubber:
        stubber.add_response("receive_message", {"Messages":[{"Body":event(message_id), "ReceiptHandle":"receipt"}]}, receive)
        stubber.add_response("delete_message", {}, {"QueueUrl":queue, "ReceiptHandle":"receipt"})
        assert email_feedback.poll_one(sqs, queue, DB, TOPIC, ACCOUNT, CONFIG)
        stubber.add_response("receive_message", {"Messages":[{"Body":event(uuid4()), "ReceiptHandle":"other"}]}, receive)
        with pytest.raises(ValueError, match="correlated"):
            email_feedback.poll_one(sqs, queue, DB, TOPIC, ACCOUNT, CONFIG)
        stubber.assert_no_pending_responses()
