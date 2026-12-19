"""Record minimal SNS notification signals in an idempotent DynamoDB audit ledger."""
import json
import os
import time
from uuid import UUID

import boto3
from botocore.exceptions import ClientError

RETENTION_SECONDS = 7 * 24 * 60 * 60


def parse_event(event, expected_topic):
    """Reject malformed or unexpected records before writing any batch item."""
    if not isinstance(event, dict) or not isinstance(event.get("Records"), list) or not event["Records"]:
        raise ValueError("Invalid SNS event")
    identifiers = []
    for record in event["Records"]:
        if not isinstance(record, dict) or record.get("EventSource") != "aws:sns":
            raise ValueError("Invalid SNS record")
        sns = record.get("Sns")
        if not isinstance(sns, dict) or sns.get("TopicArn") != expected_topic:
            raise ValueError("Unexpected SNS topic")
        try:
            payload = json.loads(sns["Message"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid notification event") from exc
        if (not isinstance(payload, dict) or set(payload) != {"schema_version", "event_type", "event_id"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or payload["event_type"] != "NotificationAvailable"
                or not isinstance(payload["event_id"], str)):
            raise ValueError("Invalid notification event")
        try:
            event_id = str(UUID(payload["event_id"]))
        except ValueError as exc:
            raise ValueError("Invalid notification event") from exc
        if event_id != payload["event_id"]:
            raise ValueError("Invalid notification event")
        identifiers.append(event_id)
    return identifiers


def handle(event, *, client, table_name, topic_arn, now):
    if not table_name or not topic_arn:
        raise ValueError("Audit configuration is incomplete")
    identifiers = parse_event(event, topic_arn)
    recorded = duplicates = 0
    for event_id in identifiers:
        try:
            client.put_item(
                TableName=table_name,
                Item={"event_id": {"S": event_id}, "event_type": {"S": "NotificationAvailable"},
                      "received_at": {"N": str(now)}, "expires_at": {"N": str(now + RETENTION_SECONDS)}},
                ConditionExpression="attribute_not_exists(event_id) OR expires_at <= :now",
                ExpressionAttributeValues={":now": {"N": str(now)}},
            )
            recorded += 1
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            duplicates += 1
    return {"recorded": recorded, "duplicates": duplicates}


def lambda_handler(event, context):
    return handle(event, client=boto3.client("dynamodb"), table_name=os.environ["AUDIT_TABLE_NAME"],
                  topic_arn=os.environ["SNS_TOPIC_ARN"], now=int(time.time()))
