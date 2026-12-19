import io
from uuid import uuid4
import pytest
from app.storage import LocalTicketDocumentStorage, S3TicketDocumentStorage, TicketStorageUnavailable, ticket_document_storage

class FakeS3:
    def __init__(self):
        self.objects = {}
        self.calls = []
        self.corrupt = False
    def put_object(self, **kwargs):
        self.calls.append(kwargs)
        self.objects[(kwargs["Bucket"],kwargs["Key"])] = kwargs["Body"]
    def get_object(self, **kwargs):
        content = self.objects[(kwargs["Bucket"],kwargs["Key"])]
        return {"Body":io.BytesIO(b"wrong" if self.corrupt else content)}

def test_local_storage_preserves_document():
    assert LocalTicketDocumentStorage().store_and_read(uuid4(),b"ticket") == b"ticket"

def test_s3_stores_private_encrypted_content_at_deterministic_keys():
    client, ticket_id = FakeS3(), uuid4()
    store = S3TicketDocumentStorage(client,"private-ticket-bucket")
    content = b"ticket code: secret"
    assert store.store_and_read(ticket_id,content) == content
    assert store.store_and_read(ticket_id,content) == content
    assert client.calls[0]["Key"] == client.calls[1]["Key"]
    assert client.calls[0]["Key"].startswith(f"ticket-documents/{ticket_id}/")
    assert "secret" not in client.calls[0]["Key"]
    assert client.calls[0]["ServerSideEncryption"] == "AES256"
    assert client.calls[0]["CacheControl"] == "no-store"
    assert "ACL" not in client.calls[0]
    store.store_and_read(ticket_id,b"ticket cancelled")
    assert client.calls[-1]["Key"] != client.calls[0]["Key"]

def test_s3_rejects_corrupted_documents_and_provider_errors():
    client = FakeS3(); store = S3TicketDocumentStorage(client,"private-ticket-bucket")
    client.corrupt = True
    with pytest.raises(TicketStorageUnavailable):
        store.store_and_read(uuid4(),b"ticket")
    def fail(**kwargs): raise RuntimeError("sensitive provider detail")
    client.put_object = fail
    with pytest.raises(TicketStorageUnavailable, match="unavailable") as error:
        store.store_and_read(uuid4(),b"ticket")
    assert "sensitive provider detail" not in str(error.value)

def test_s3_configuration_fails_closed_without_bucket(monkeypatch):
    monkeypatch.setenv("TICKET_DOCUMENT_STORAGE","s3")
    monkeypatch.delenv("TICKET_S3_BUCKET",raising=False)
    with pytest.raises(TicketStorageUnavailable):
        ticket_document_storage()
    monkeypatch.setenv("TICKET_DOCUMENT_STORAGE","typo")
    with pytest.raises(TicketStorageUnavailable):
        ticket_document_storage()


def test_s3_adapter_uses_valid_sdk_requests():
    import hashlib
    import boto3
    from botocore.response import StreamingBody
    from botocore.stub import Stubber

    ticket_id, content = uuid4(), b"ticket document"
    key = f"ticket-documents/{ticket_id}/{hashlib.sha256(content).hexdigest()}.txt"
    client = boto3.client("s3", region_name="eu-west-3",
                          aws_access_key_id="testing", aws_secret_access_key="testing")
    with Stubber(client) as stubber:
        stubber.add_response("put_object", {}, {
            "Bucket": "private-ticket-bucket", "Key": key, "Body": content,
            "ContentType": "text/plain; charset=utf-8", "CacheControl": "no-store",
            "ServerSideEncryption": "AES256",
        })
        stubber.add_response("get_object", {"Body": StreamingBody(io.BytesIO(content), len(content))},
                             {"Bucket": "private-ticket-bucket", "Key": key})
        assert S3TicketDocumentStorage(client, "private-ticket-bucket").store_and_read(ticket_id, content) == content
        stubber.assert_no_pending_responses()
