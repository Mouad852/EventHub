from uuid import uuid4

from fastapi.testclient import TestClient

from app.access import AccessChecker, access_checker
from app.application.ports import AuthorizationUnavailable
from app.domain import Ticket
from app.main import app, repository
from app.security import Principal, current_user


def test_authorization_failure_maps_to_service_unavailable():
    ticket = Ticket(uuid4(), uuid4(), uuid4(), "secret", "ISSUED")
    class Repo:
        def get(self, _): return ticket
    class Access:
        def order_owner(self, _): raise AuthorizationUnavailable("Authorization service unavailable")
    app.dependency_overrides[repository] = lambda: Repo()
    app.dependency_overrides[access_checker] = lambda: Access()
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
    try:
        with TestClient(app) as client:
            response = client.get(f"/tickets/{ticket.ticket_id}")
        assert response.status_code == 503
        assert "secret" not in response.text
    finally:
        app.dependency_overrides.clear()


def test_invalid_authorization_response_uses_port_error(monkeypatch):
    checker = AccessChecker("http://orders", "http://availability", "test")
    monkeypatch.setattr(checker, "_get", lambda _: {"attendee_id": "not-a-uuid"})
    try:
        checker.order_owner(uuid4())
    except AuthorizationUnavailable as exc:
        assert str(exc) == "Authorization response invalid"
    else:
        raise AssertionError("invalid identity must fail closed")
