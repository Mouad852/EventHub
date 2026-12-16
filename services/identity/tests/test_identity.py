import os
from uuid import uuid4
import psycopg
import pytest
from fastapi.testclient import TestClient
from app.main import app, repository
from app.repository import IdentityRepository

DB = os.getenv("IDENTITY_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5436/eventhub_identity_test")
PASSWORD = "a-long-test-password"


@pytest.fixture
def context():
    repo = IdentityRepository(DB)
    suffix = str(uuid4())
    admin = repo.register(f"admin-{suffix}@example.test", "Admin", PASSWORD, "administrator")
    admin_token = repo.login(admin.email, PASSWORD)
    app.dependency_overrides[repository] = lambda: repo
    with TestClient(app) as client:
        yield client, repo, suffix, admin, admin_token
    app.dependency_overrides.clear()
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM identity_sessions WHERE user_id IN (SELECT user_id FROM identity_users WHERE email LIKE %s)", (f"%-{suffix}@example.test",))
        conn.execute("DELETE FROM identity_users WHERE email LIKE %s", (f"%-{suffix}@example.test",))


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_registration_login_profile_and_logout(context):
    client, repo, suffix, _, _ = context
    email = f"user-{suffix}@example.test"
    body = {"email":email,"display_name":"Student","password":PASSWORD,"role":"attendee"}
    created = client.post("/register", json=body)
    assert created.status_code == 201 and "password_hash" not in created.json()
    assert client.post("/register", json=body).status_code == 409
    assert client.post("/register", json={**body,"role":"administrator"}).status_code == 422
    assert client.post("/login", json={"email":email,"password":"wrong"}).status_code == 401
    login = client.post("/login", json={"email":email,"password":PASSWORD})
    assert login.status_code == 200 and login.headers["cache-control"] == "no-store"
    token = login.json()["access_token"]
    assert client.get("/me", headers=auth(token)).json()["email"] == email
    assert client.patch("/me", json={"display_name":"Updated"}, headers=auth(token)).json()["display_name"] == "Updated"
    assert client.post("/logout", headers=auth(token)).status_code == 204
    assert client.get("/me", headers=auth(token)).status_code == 401


def test_administrator_block_revokes_sessions_and_enforces_role(context):
    client, repo, suffix, admin, admin_token = context
    user = repo.register(f"user-{suffix}@example.test", "User", PASSWORD, "organizer")
    token = repo.login(user.email, PASSWORD)
    assert client.get("/admin/users", headers=auth(token)).status_code == 403
    assert client.get("/admin/users", headers=auth(admin_token)).status_code == 200
    assert client.post(f"/admin/users/{admin.user_id}/block", headers=auth(token)).status_code == 403
    assert client.post(f"/admin/users/{admin.user_id}/block", headers=auth(admin_token)).status_code == 409
    assert client.post(f"/admin/users/{user.user_id}/block", headers=auth(admin_token)).status_code == 200
    assert client.get("/me", headers=auth(token)).status_code == 401
    assert client.post("/login", json={"email":user.email,"password":PASSWORD}).status_code == 401
    assert client.post(f"/admin/users/{user.user_id}/unblock", headers=auth(admin_token)).status_code == 200
    assert client.get("/me", headers=auth(token)).status_code == 401
    assert client.post("/login", json={"email":user.email,"password":PASSWORD}).status_code == 200


def test_expired_session_is_rejected(context):
    client, repo, suffix, _, _ = context
    user = repo.register(f"user-{suffix}@example.test", "User", PASSWORD, "attendee")
    token = repo.login(user.email, PASSWORD)
    with psycopg.connect(DB) as conn:
        conn.execute("UPDATE identity_sessions SET expires_at=clock_timestamp()-interval '1 second' WHERE user_id=%s", (user.user_id,))
    assert client.get("/me", headers=auth(token)).status_code == 401
