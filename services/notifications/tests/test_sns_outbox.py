import json
from uuid import uuid4

import psycopg
import pytest

from app.main import Message
from app.repository import NotificationRepository
from app.sns_outbox import claim, finish, publish_one
from test_notifications import DB


@pytest.fixture
def pending(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_SNS_ENABLED", "true")
    message = Message(message_key=str(uuid4()), order_id=uuid4(), user_id=uuid4(),
                      event_id=uuid4(), kind="confirmation", recipient_email="private@example.test",
                      subject="Private subject", body="Private body")
    repo = NotificationRepository(DB)
    assert repo.send(message)["status"] == "sent"
    with psycopg.connect(DB) as conn:
        message_id = conn.execute("SELECT message_id FROM notification_messages WHERE order_id=%s",
                                  (message.order_id,)).fetchone()[0]
    yield repo, message, message_id
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (message.order_id,))
        conn.execute("DELETE FROM notification_redactions WHERE order_id=%s", (message.order_id,))


def test_publish_is_minimal_and_duplicate_does_not_requeue(pending):
    repo, message, message_id = pending
    assert repo.send(message)["status"] == "duplicate"
    class Client:
        def publish(self, **kwargs):
            assert kwargs["TopicArn"] == "arn:example"
            assert json.loads(kwargs["Message"]) == {"schema_version": 1,
                "event_type": "NotificationAvailable", "event_id": str(message_id)}
            assert "private" not in kwargs["Message"].lower()
    assert publish_one(DB, Client(), "arn:example")
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM notification_sns_outbox WHERE message_id=%s",
                            (message_id,)).fetchone()[0] == "PUBLISHED"
    assert not publish_one(DB, Client(), "arn:example")


def test_publish_failure_retries_and_stale_lease_cannot_finish(pending):
    _, _, message_id = pending
    class Client:
        def publish(self, **kwargs):
            raise RuntimeError("provider error")
    assert publish_one(DB, Client(), "arn:example")
    with psycopg.connect(DB) as conn:
        row = conn.execute("SELECT status,attempts,lease_token FROM notification_sns_outbox WHERE message_id=%s",
                           (message_id,)).fetchone()
        assert row == ("PENDING", 1, None)
        conn.execute("UPDATE notification_sns_outbox SET next_attempt_at=clock_timestamp() WHERE message_id=%s", (message_id,))
    claimed_id, token = claim(DB)
    assert claimed_id == message_id
    finish(DB, message_id, uuid4(), True)
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM notification_sns_outbox WHERE message_id=%s", (message_id,)).fetchone()[0] == "PENDING"
    finish(DB, message_id, token, True)


def test_redaction_removes_pending_signal(pending):
    repo, message, message_id = pending
    repo.redact(message.order_id)
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT 1 FROM notification_sns_outbox WHERE message_id=%s", (message_id,)).fetchone() is None


def test_targeted_claim_never_publishes_another_pending_message(pending):
    repo, _, first_id = pending
    other = Message(message_key=str(uuid4()), order_id=uuid4(), user_id=uuid4(), event_id=uuid4(),
                    kind="confirmation", recipient_email="test@example.test", subject="Test", body="Test")
    try:
        repo.send(other)
        with psycopg.connect(DB) as conn:
            second_id = conn.execute("SELECT message_id FROM notification_messages WHERE order_id=%s",
                                     (other.order_id,)).fetchone()[0]
        claimed_id, token = claim(DB, second_id)
        assert claimed_id == second_id
        finish(DB, claimed_id, token, True)
        with psycopg.connect(DB) as conn:
            assert conn.execute("SELECT status FROM notification_sns_outbox WHERE message_id=%s",
                                (first_id,)).fetchone()[0] == "PENDING"
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (other.order_id,))


def test_sns_request_matches_aws_sdk(pending):
    import boto3
    from botocore.stub import Stubber

    _, _, message_id = pending
    client = boto3.client("sns", region_name="eu-west-3", aws_access_key_id="testing",
                          aws_secret_access_key="testing")
    topic = "arn:aws:sns:eu-west-3:123456789012:eventhub-test"
    payload = json.dumps({"schema_version": 1, "event_type": "NotificationAvailable",
                          "event_id": str(message_id)}, separators=(",", ":"))
    with Stubber(client) as stubber:
        stubber.add_response("publish", {"MessageId": str(uuid4())},
                             {"TopicArn": topic, "Message": payload})
        assert publish_one(DB, client, topic)
        stubber.assert_no_pending_responses()
