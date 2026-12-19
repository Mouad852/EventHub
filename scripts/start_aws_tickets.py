"""Start the local ticket container with short-lived, bucket-scoped AWS credentials."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT = Path(__file__).resolve().parent.parent


def main():
    bucket_file = ROOT / ".eventhub-aws-bucket"
    if not bucket_file.is_file():
        raise RuntimeError("Missing .eventhub-aws-bucket; configure the private bucket first")
    bucket = bucket_file.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise RuntimeError("Invalid bucket name")
    policy = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"],
        "Resource": f"arn:aws:s3:::{bucket}/ticket-documents/*",
    }]}
    credentials = boto3.client("sts", region_name="eu-west-3").get_federation_token(
        Name="eventhub-local-tickets", DurationSeconds=3600, Policy=json.dumps(policy)
    )["Credentials"]
    environment = os.environ.copy()
    environment.update({
        "EVENTHUB_S3_BUCKET": bucket,
        "EVENTHUB_AWS_ACCESS_KEY_ID": credentials["AccessKeyId"],
        "EVENTHUB_AWS_SECRET_ACCESS_KEY": credentials["SecretAccessKey"],
        "EVENTHUB_AWS_SESSION_TOKEN": credentials["SessionToken"],
    })
    subprocess.run(["docker", "compose", "-f", "compose.yaml", "-f", "compose.aws.yaml",
                    "up", "-d", "--no-deps", "tickets"], cwd=ROOT, env=environment, check=True)
    print("Ticket service started in S3 mode. Temporary credentials expire at",
          credentials["Expiration"].isoformat())


if __name__ == "__main__":
    try:
        main()
    except (BotoCoreError, ClientError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Unable to start AWS ticket service: {type(error).__name__}", file=sys.stderr)
        sys.exit(1)
