"""Check administrator email-review access with a disposable local record; sends no email."""
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import psycopg
from smoke_auth import admin_token, bearer, clean_users, create_user

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services/notifications"))
from app.main import Message
from app.repository import NotificationRepository
from app.email_feedback import process as process_feedback

DB = "postgresql://eventhub:eventhub_local@127.0.0.1:5438/eventhub_notifications"
BASE = "http://127.0.0.1:8088/api/notifications"


def call(path, headers=None, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    request = Request(BASE + path, data=data, method=method, headers={"Content-Type":"application/json", **(headers or {})})
    with urlopen(request, timeout=8) as response:
        return json.load(response)


def rejected(path, status, headers=None):
    try:
        call(path, headers)
    except HTTPError as exc:
        assert exc.code == status
        return
    raise AssertionError("Access unexpectedly allowed")


def main():
    users, order_id, user_id = [], uuid4(), None
    try:
        user_id, attendee = create_user("attendee")
        users.append(user_id)
        other_id, other = create_user("attendee")
        users.append(other_id)
        admin = admin_token()
        assert call("/preferences", bearer(attendee)) == {"email_enabled":False}
        assert call("/preferences/email", bearer(attendee), {"email_enabled":True}, method="PUT") == {"email_enabled":True}
        assert call("/preferences", bearer(other)) == {"email_enabled":False}
        assert call("/preferences/email", bearer(attendee), {"email_enabled":False}, method="PUT") == {"email_enabled":False}
        assert call("/preferences/email", bearer(attendee), {"email_enabled":True}, method="PUT") == {"email_enabled":True}
        os.environ["NOTIFICATION_EMAIL_ENABLED"] = "true"
        os.environ["NOTIFICATION_SNS_ENABLED"] = "false"
        message = Message(message_key="review-smoke:" + str(order_id), order_id=order_id,
                          user_id=user_id, event_id=uuid4(), kind="confirmation",
                          recipient_email="synthetic@example.test", subject="Synthetic", body="Synthetic")
        NotificationRepository(DB).send(message)
        with psycopg.connect(DB) as conn:
            message_id = conn.execute("SELECT message_id FROM notification_messages WHERE order_id=%s", (order_id,)).fetchone()[0]
            conn.execute("UPDATE notification_email_delivery SET status='REVIEW',attempts=1 WHERE message_id=%s", (message_id,))
        topic = "arn:aws:sns:eu-west-3:123456789012:synthetic-feedback"
        payload = {"eventType":"Delivery", "mail":{"sendingAccountId":"123456789012", "messageId":"synthetic-provider-id",
                   "tags":{"ses:configuration-set":["synthetic"], "eventhub_message_id":[str(message_id)]}}}
        envelope = json.dumps({"Type":"Notification", "TopicArn":topic, "MessageId":str(uuid4()), "Message":json.dumps(payload)})
        assert process_feedback(DB, envelope, topic, "123456789012", "synthetic") == "recorded"
        feedback_path = f"/admin/email-deliveries/{message_id}/events"
        rejected(feedback_path, 403, bearer(attendee))
        events = call(feedback_path, bearer(admin))
        assert len(events) == 1 and events[0]["event_type"] == "Delivery"
        payload["eventType"] = "Complaint"
        complaint = json.dumps({"Type":"Notification", "TopicArn":topic, "MessageId":str(uuid4()), "Message":json.dumps(payload)})
        assert process_feedback(DB, complaint, topic, "123456789012", "synthetic") == "recorded"
        suppressions_path = "/admin/email-suppressions"
        rejected(suppressions_path, 403, bearer(attendee))
        suppression = next(item for item in call(suppressions_path, bearer(admin)) if item["user_id"] == str(user_id))
        clear = call(f"{suppressions_path}/{user_id}/clear", bearer(admin),
                     {"reason":"Synthetic review", "expected_version":suppression["version"], "confirmed_recipient_safe":True})
        assert clear["status"] == "cleared"
        suppression_history = call(f"{suppressions_path}/{user_id}/history", bearer(admin))
        assert len(suppression_history) == 1 and suppression_history[0]["previous_reason"] == "complaint"
        with psycopg.connect(DB) as conn:
            conn.execute("UPDATE notification_email_delivery SET status='REVIEW' WHERE message_id=%s", (message_id,))
        path = "/admin/email-deliveries/review"
        rejected(path, 401)
        rejected(path, 403, bearer(attendee))
        result = call(path, bearer(admin))
        row = next(item for item in result if item["message_id"] == str(message_id))
        assert "recipient_email" not in row and "body" not in row
        resolved = call(f"/admin/email-deliveries/{message_id}/resolve", bearer(admin),
                        {"action":"cancel", "reason":"Synthetic test", "expected_updated_at":row["updated_at"]})
        assert resolved["status"] == "CANCELLED"
        history = call(f"/admin/email-deliveries/{message_id}/history", bearer(admin))
        assert len(history) == 1 and history[0]["action"] == "cancel"
        print("PASS: gateway email preferences, review, feedback, suppression and access controls")
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (order_id,))
            if user_id:
                conn.execute("DELETE FROM notification_email_suppression WHERE user_id=%s", (user_id,))
                conn.execute("DELETE FROM notification_email_suppression_audit WHERE user_id=%s", (user_id,))
            for known_user in users:
                conn.execute("DELETE FROM notification_email_preferences WHERE user_id=%s", (known_user,))
        clean_users(users)


if __name__ == "__main__":
    main()
