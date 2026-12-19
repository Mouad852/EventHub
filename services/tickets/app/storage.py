"""Ticket-document storage ports and local/Amazon S3 adapters."""
import hashlib
import hmac
import os
from typing import Protocol
from uuid import UUID


class TicketStorageUnavailable(Exception):
    pass


class TicketDocumentStorage(Protocol):
    def store_and_read(self, ticket_id: UUID, content: bytes) -> bytes: ...


class LocalTicketDocumentStorage:
    def store_and_read(self, ticket_id: UUID, content: bytes) -> bytes:
        return content


class S3TicketDocumentStorage:
    def __init__(self, client, bucket: str):
        if not bucket:
            raise TicketStorageUnavailable("Ticket storage is not configured")
        self.client = client
        self.bucket = bucket

    def store_and_read(self, ticket_id: UUID, content: bytes) -> bytes:
        # A content-addressed key prevents different ticket states overwriting one another.
        digest = hashlib.sha256(content).hexdigest()
        key = f"ticket-documents/{ticket_id}/{digest}.txt"
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=content,
                                   ContentType="text/plain; charset=utf-8", CacheControl="no-store",
                                   ServerSideEncryption="AES256")
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            stream = response["Body"]
            try:
                stored = stream.read(len(content) + 1)
            finally:
                stream.close()
            if not hmac.compare_digest(stored, content):
                raise TicketStorageUnavailable("Stored ticket does not match the current document")
            return stored
        except TicketStorageUnavailable:
            raise
        except Exception as exc:
            # Do not expose provider errors or credentials to the HTTP client.
            raise TicketStorageUnavailable("Ticket storage is unavailable") from exc


def ticket_document_storage() -> TicketDocumentStorage:
    mode = os.getenv("TICKET_DOCUMENT_STORAGE", "local").lower()
    if mode == "local":
        return LocalTicketDocumentStorage()
    if mode != "s3":
        raise TicketStorageUnavailable("Ticket storage mode is invalid")
    bucket = os.getenv("TICKET_S3_BUCKET")
    if not bucket:
        raise TicketStorageUnavailable("Ticket storage is not configured")
    try:
        import boto3
        from botocore.config import Config
        client = boto3.client("s3", region_name=os.getenv("AWS_REGION") or None,
                              config=Config(connect_timeout=2, read_timeout=4, retries={"mode":"standard", "total_max_attempts":2}))
        return S3TicketDocumentStorage(client, bucket)
    except Exception as exc:
        raise TicketStorageUnavailable("Ticket storage is unavailable") from exc
