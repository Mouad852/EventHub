"""Verify the existing private S3 ticket adapter using one disposable synthetic object."""
from pathlib import Path
import sys
from uuid import uuid4

import boto3


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "tickets"))
from app.storage import S3TicketDocumentStorage


def main():
    bucket = (ROOT / ".eventhub-aws-bucket").read_text(encoding="utf-8").strip()
    client = boto3.client("s3", region_name="eu-west-3")
    written = []

    class RecordingClient:
        def put_object(self, **kwargs):
            result = client.put_object(**kwargs)
            written.append(kwargs["Key"])
            return result

        def get_object(self, **kwargs):
            return client.get_object(**kwargs)

    try:
        body = b"Synthetic ticket document for local verification."
        assert S3TicketDocumentStorage(RecordingClient(), bucket).store_and_read(uuid4(), body) == body
        print("PASS: private S3 ticket adapter stored and retrieved a synthetic document")
    finally:
        for key in written:
            client.delete_object(Bucket=bucket, Key=key)


if __name__ == "__main__": main()
