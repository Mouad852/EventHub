import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import boto3
import pytest
from botocore.stub import Stubber

spec = importlib.util.spec_from_file_location("audit_handler", Path(__file__).parents[1] / "handler.py")
handler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handler)

TOPIC = "arn:aws:sns:eu-west-3:123456789012:eventhub"


def sns_record(event_id, **extra):
    body = {"schema_version": 1, "event_type": "NotificationAvailable", "event_id": str(event_id), **extra}
    return {"EventSource": "aws:sns", "Sns": {"TopicArn": TOPIC, "Message": json.dumps(body)}}


def expected_item(event_id, now=1000):
    return {"TableName": "audit", "Item": {"event_id": {"S": str(event_id)},
            "event_type": {"S": "NotificationAvailable"}, "received_at": {"N": str(now)},
            "expires_at": {"N": str(now + handler.RETENTION_SECONDS)}},
            "ConditionExpression": "attribute_not_exists(event_id) OR expires_at <= :now",
            "ExpressionAttributeValues": {":now": {"N": str(now)}}}


def dynamodb():
    return boto3.client("dynamodb", region_name="eu-west-3", aws_access_key_id="testing",
                        aws_secret_access_key="testing")


def test_sdk_write_and_duplicate_are_idempotent():
    event_id = uuid4()
    event = {"Records": [sns_record(event_id), sns_record(event_id)]}
    client = dynamodb()
    with Stubber(client) as stubber:
        stubber.add_response("put_item", {}, expected_item(event_id))
        stubber.add_client_error("put_item", service_error_code="ConditionalCheckFailedException",
                                 expected_params=expected_item(event_id))
        assert handler.handle(event, client=client, table_name="audit", topic_arn=TOPIC, now=1000) == {
            "recorded": 1, "duplicates": 1}
        stubber.assert_no_pending_responses()


def test_provider_error_propagates_for_retry():
    event_id, client = uuid4(), dynamodb()
    with Stubber(client) as stubber:
        stubber.add_client_error("put_item", service_error_code="InternalServerError",
                                 expected_params=expected_item(event_id))
        with pytest.raises(Exception) as exc:
            handler.handle({"Records": [sns_record(event_id)]}, client=client,
                           table_name="audit", topic_arn=TOPIC, now=1000)
        assert exc.value.response["Error"]["Code"] == "InternalServerError"


def test_retry_after_partial_batch_does_not_duplicate_the_first_record():
    first, second, client = uuid4(), uuid4(), dynamodb()
    event = {"Records": [sns_record(first), sns_record(second)]}
    with Stubber(client) as stubber:
        stubber.add_response("put_item", {}, expected_item(first))
        stubber.add_client_error("put_item", service_error_code="InternalServerError",
                                 expected_params=expected_item(second))
        stubber.add_client_error("put_item", service_error_code="ConditionalCheckFailedException",
                                 expected_params=expected_item(first))
        stubber.add_response("put_item", {}, expected_item(second))
        with pytest.raises(Exception):
            handler.handle(event, client=client, table_name="audit", topic_arn=TOPIC, now=1000)
        assert handler.handle(event, client=client, table_name="audit", topic_arn=TOPIC, now=1000) == {
            "recorded": 1, "duplicates": 1}
        stubber.assert_no_pending_responses()


@pytest.mark.parametrize("invalid", [
    {}, {"Records": []}, {"Records": [{"EventSource": "aws:sqs"}]},
    {"Records": [sns_record(uuid4(), email="private@example.test")]},
    {"Records": [sns_record("not-a-uuid")]},
    {"Records": [sns_record(uuid4(), schema_version=True)]},
    {"Records": [{"EventSource": "aws:sns", "Sns": {"TopicArn": "wrong", "Message": "{}"}}]},
])
def test_invalid_events_are_rejected_before_any_write(invalid):
    class NeverWrite:
        def put_item(self, **kwargs):
            raise AssertionError("Unexpected write")
    with pytest.raises(ValueError):
        handler.handle(invalid, client=NeverWrite(), table_name="audit", topic_arn=TOPIC, now=1000)


def test_invalid_second_record_prevents_first_write():
    class NeverWrite:
        def put_item(self, **kwargs):
            raise AssertionError("Unexpected write")
    with pytest.raises(ValueError):
        handler.handle({"Records": [sns_record(uuid4()), sns_record("invalid")]}, client=NeverWrite(),
                       table_name="audit", topic_arn=TOPIC, now=1000)
