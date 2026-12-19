"""Check the Lambda on-failure queue using one deliberately invalid synthetic event."""
import json
from pathlib import Path
import time
from uuid import uuid4

import boto3

ROOT = Path(__file__).resolve().parent.parent


def main():
    state = json.loads((ROOT / ".eventhub-aws-audit.json").read_text())
    region = state["region"]
    details = boto3.client("cloudformation", region_name=region).describe_stacks(
        StackName=state["stack_name"])["Stacks"][0]
    out = {item["OutputKey"]: item["OutputValue"] for item in details["Outputs"]}
    sqs = boto3.client("sqs", region_name=region)
    lamb = boto3.client("lambda", region_name=region)
    sns = boto3.client("sns", region_name=region)
    attributes = sqs.get_queue_attributes(QueueUrl=out["QueueUrl"], AttributeNames=[
        "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
    if any(int(value) for value in attributes.values()):
        raise RuntimeError("Failure queue is not empty; refusing to consume other messages")
    existing = lamb.get_function_event_invoke_config(FunctionName=out["FunctionName"])
    options = {key: existing[key] for key in ("MaximumRetryAttempts", "MaximumEventAgeInSeconds", "DestinationConfig")}
    marker = str(uuid4())
    try:
        lamb.put_function_event_invoke_config(FunctionName=out["FunctionName"],
            MaximumRetryAttempts=0, MaximumEventAgeInSeconds=options["MaximumEventAgeInSeconds"],
            DestinationConfig=options["DestinationConfig"])
        sns.publish(TopicArn=out["TopicArn"], Message=json.dumps({"synthetic_failure_test": marker}))
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            messages = sqs.receive_message(QueueUrl=out["QueueUrl"], WaitTimeSeconds=5, VisibilityTimeout=30).get("Messages", [])
            for message in messages:
                if marker not in message["Body"]:
                    sqs.change_message_visibility(QueueUrl=out["QueueUrl"], ReceiptHandle=message["ReceiptHandle"], VisibilityTimeout=0)
                    raise RuntimeError("Unexpected queue message; left it untouched")
                sqs.delete_message(QueueUrl=out["QueueUrl"], ReceiptHandle=message["ReceiptHandle"])
                print("PASS: failed Lambda invocation reached the encrypted failure queue")
                return
        raise RuntimeError("Failure did not reach the queue within 90 seconds")
    finally:
        lamb.put_function_event_invoke_config(FunctionName=out["FunctionName"], **options)
        print("Restored the original Lambda retry configuration")


if __name__ == "__main__":
    main()
