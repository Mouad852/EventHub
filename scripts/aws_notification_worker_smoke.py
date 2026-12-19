"""Exercise the running notification API and SNS worker using a synthetic record."""
import json
from pathlib import Path
import time
from uuid import uuid4

import boto3
import psycopg
from smoke_auth import INTERNAL_KEY, call

ROOT = Path(__file__).resolve().parent.parent
DB = "postgresql://eventhub:eventhub_local@127.0.0.1:5438/eventhub_notifications"


def main():
    state = json.loads((ROOT / ".eventhub-aws-audit.json").read_text())
    region = state["region"]
    stack = boto3.client("cloudformation", region_name=region).describe_stacks(StackName=state["stack_name"])["Stacks"][0]
    table = next(x["OutputValue"] for x in stack["Outputs"] if x["OutputKey"] == "TableName")
    db = boto3.client("dynamodb", region_name=region)
    order = uuid4()
    try:
        message = {"message_key": "aws-worker-smoke:" + str(order), "order_id": str(order),
                   "user_id": str(uuid4()), "event_id": str(uuid4()), "kind": "confirmation",
                   "recipient_email": "synthetic@example.test", "subject": "Synthetic", "body": "Synthetic"}
        assert call(8006, "/internal/messages", message, {"X-Internal-Key": INTERNAL_KEY})["status"] == "sent"
        with psycopg.connect(DB) as conn:
            message_id = conn.execute("SELECT message_id FROM notification_messages WHERE order_id=%s", (order,)).fetchone()[0]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with psycopg.connect(DB) as conn:
                row = conn.execute("SELECT status FROM notification_sns_outbox WHERE message_id=%s", (message_id,)).fetchone()
            item = db.get_item(TableName=table, Key={"event_id": {"S": str(message_id)}}, ConsistentRead=True).get("Item")
            if row and row[0] == "PUBLISHED" and item:
                print("PASS: notification API -> running SNS worker -> Lambda -> DynamoDB")
                return
            time.sleep(2)
        raise RuntimeError("Running worker did not deliver the synthetic event within 60 seconds")
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM notification_messages WHERE order_id=%s", (order,))


if __name__ == "__main__":
    main()
