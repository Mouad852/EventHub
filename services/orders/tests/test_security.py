import os
from urllib.error import URLError
import pytest
from fastapi import HTTPException
from app.security import current_user, require_internal


def test_internal_credentials_are_required(monkeypatch):
    monkeypatch.setenv("EVENTHUB_INTERNAL_KEY", "test-internal-secret")
    with pytest.raises(HTTPException) as exc:
        require_internal("wrong")
    assert exc.value.status_code == 403
    require_internal("test-internal-secret")


def test_identity_outage_fails_closed(monkeypatch):
    monkeypatch.setenv("IDENTITY_URL", "http://identity")
    def unavailable(*args, **kwargs):
        raise URLError("offline")
    monkeypatch.setattr("app.security.urlopen", unavailable)
    with pytest.raises(HTTPException) as exc:
        current_user("Bearer sample-token")
    assert exc.value.status_code == 503


def test_missing_bearer_is_rejected():
    with pytest.raises(HTTPException) as exc:
        current_user(None)
    assert exc.value.status_code == 401
