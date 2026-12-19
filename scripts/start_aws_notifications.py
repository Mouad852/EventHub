"""Enable the local SNS outbox with one-hour, topic-scoped credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT = Path(__file__).resolve().parent.parent


def main():
    state = json.loads((ROOT / ".eventhub-aws-audit.json").read_text(encoding="utf-8"))
    region = state["region"]
    stack = boto3.client("cloudformation", region_name=region).describe_stacks(
        StackName=state["stack_name"])["Stacks"][0]
    if stack["StackStatus"] != "CREATE_COMPLETE":
        raise RuntimeError("AWS audit stack is not ready")
    topic = next(item["OutputValue"] for item in stack["Outputs"] if item["OutputKey"] == "TopicArn")
    policy = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sns:Publish", "Resource": topic}]}
    credentials = boto3.client("sts", region_name=region).get_federation_token(
        Name="eventhub-notification-sns", DurationSeconds=3600, Policy=json.dumps(policy))["Credentials"]
    environment = os.environ.copy()
    environment.update({"EVENTHUB_SNS_TOPIC_ARN": topic,
                        "EVENTHUB_SNS_ACCESS_KEY_ID": credentials["AccessKeyId"],
                        "EVENTHUB_SNS_SECRET_ACCESS_KEY": credentials["SecretAccessKey"],
                        "EVENTHUB_SNS_SESSION_TOKEN": credentials["SessionToken"]})
    subprocess.run(["docker", "compose", "-f", "compose.yaml", "-f", "compose.sns.yaml", "up", "-d",
                    "--no-deps", "notifications", "notification-sns-worker"],
                   cwd=ROOT, env=environment, check=True)
    print("SNS notification worker started. Temporary credentials expire at", credentials["Expiration"].isoformat())


if __name__ == "__main__":
    try:
        main()
    except (BotoCoreError, ClientError, OSError, RuntimeError, ValueError, KeyError, StopIteration,
            subprocess.CalledProcessError) as error:
        print(f"Unable to start SNS notification worker: {type(error).__name__}", file=sys.stderr)
        sys.exit(1)
