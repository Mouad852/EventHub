"""Exercise a synthetic notification through the local outbox and AWS audit stack."""
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

import boto3
import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services/notifications"))
from app.main import Message
from app.repository import NotificationRepository
from app.sns_outbox import publish_one

DB = "postgresql://eventhub:eventhub_local@127.0.0.1:5438/eventhub_notifications"


def main():
    state = json.loads((ROOT / ".eventhub-aws-audit.json").read_text())
    region, stack = state["region"], state["stack_name"]
    cf = boto3.client("cloudformation", region_name=region)
    details = cf.describe_stacks(StackName=stack)["Stacks"][0]
    if details["StackStatus"] != "CREATE_COMPLETE":
        raise RuntimeError("Audit stack is not ready")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in details["Outputs"]}
    sns = boto3.client("sns", region_name=region)
    dynamodb = boto3.client("dynamodb", region_name=region)
    order_id = uuid4()
    message = Message(message_key="aws-smoke:" + str(order_id), order_id=order_id, user_id=uuid4(),
                      event_id=uuid4(), kind="confirmation", recipient_email="synthetic@example.test",
                      subject="Synthetic test", body="Synthetic test")
    os.environ["NOTIFICATION_SNS_ENABLED"] = "true"
    try:
        NotificationRepository(DB).send(message)
        with psycopg.connect(DB) as conn:
            message_id = conn.execute("SELECT message_id FROM notification_messages WHERE order_id=%s",
                                      (order_id,)).fetchone()[0]
        if not publish_one(DB, sns, outputs["TopicArn"], message_id=message_id):
            raise RuntimeError("Outbox did not contain the test event")
        with psycopg.connect(DB) as conn:
            row = conn.execute("SELECT status FROM notification_sns_outbox WHERE message_id=%s", (message_id,)).fetchone()
            if not row or row[0] != "PUBLISHED":
                raise RuntimeError("SNS rejected the outbox event")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            item = dynamodb.get_item(TableName=outputs["TableName"], Key={"event_id": {"S": str(message_id)}},
                                     ConsistentRead=True).get("Item")
            if item:
                assert set(item) == {"event_id", "event_type", "received_at", "expires_at"}
                assert item["event_type"]["S"] == "NotificationAvailable"
                print("PASS: local notification outbox -> SNS -> Lambda -> DynamoDB")
                print("Synthetic audit record will expire under the configured TTL")
                return
            time.sleep(2)
        raise RuntimeError("SNS was published but no audit record appeared within 60 seconds")
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (order_id,))


if __name__ == "__main__":
    main()
