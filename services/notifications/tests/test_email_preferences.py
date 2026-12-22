from threading import Event, Thread
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import email_delivery
from app.email_locks import USER_LOCK_NAMESPACE, user_lock_key
from app.main import Message, app, repository
from app.repository import NotificationRepository
from app.security import Principal, current_user
from test_email_delivery import queued
from test_notifications import DB


@pytest.fixture
def user():
    user_id = uuid4()
    yield user_id
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM notification_messages WHERE user_id=%s", (user_id,))
        conn.execute("DELETE FROM notification_email_preferences WHERE user_id=%s", (user_id,))


def message(user_id):
    return Message(message_key=str(uuid4()), order_id=uuid4(), user_id=user_id, event_id=uuid4(),
                   kind="confirmation", recipient_email="test@example.test", subject="Test", body="Test")


def test_default_is_off_and_opt_in_only_queues_new_messages(user, monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "true")
    repo = NotificationRepository(DB)
    assert repo.email_preference(user) == {"email_enabled":False}
    first, second = message(user), message(user)
    assert repo.send(first)["status"] == "sent"
    assert len(repo.messages(user)) == 1
    repo.set_email_preference(user, True)
    assert repo.send(first)["status"] == "duplicate"
    repo.send(second)
    with psycopg.connect(DB) as conn:
        rows = conn.execute("""SELECT m.message_key FROM notification_email_delivery d
            JOIN notification_messages m USING(message_id) WHERE m.user_id=%s""", (user,)).fetchall()
    assert rows == [(second.message_key,)]


def test_opt_out_cancels_pending_and_claimed_but_not_uncertain_submission(user, monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "true")
    repo = NotificationRepository(DB); repo.set_email_preference(user, True)
    records = [message(user) for _ in range(3)]
    for item in records:
        repo.send(item)
    with psycopg.connect(DB) as conn:
        conn.execute("""UPDATE notification_email_delivery d SET status='CLAIMED' FROM notification_messages m
            WHERE m.message_id=d.message_id AND m.message_key=%s""", (records[1].message_key,))
        conn.execute("""UPDATE notification_email_delivery d SET status='SENDING' FROM notification_messages m
            WHERE m.message_id=d.message_id AND m.message_key=%s""", (records[2].message_key,))
    assert repo.set_email_preference(user, False) == {"email_enabled":False}
    repo.set_email_preference(user, True)
    with psycopg.connect(DB) as conn:
        rows = dict(conn.execute("""SELECT m.message_key,d.status FROM notification_email_delivery d
            JOIN notification_messages m USING(message_id) WHERE m.user_id=%s""", (user,)).fetchall())
    assert [rows[item.message_key] for item in records] == ["CANCELLED","CANCELLED","SENDING"]


def test_preferences_are_authenticated_private_and_strictly_boolean(user):
    other = uuid4(); repo = NotificationRepository(DB)
    app.dependency_overrides[repository] = lambda: repo
    try:
        with TestClient(app) as client:
            assert client.get("/preferences").status_code == 401
            app.dependency_overrides[current_user] = lambda: Principal(user, "attendee")
            initial = client.get("/preferences")
            assert initial.json() == {"email_enabled":False} and initial.headers["cache-control"] == "no-store"
            assert client.put("/preferences/email", json={"email_enabled":"true"}).status_code == 422
            assert client.put("/preferences/email", json={"email_enabled":True}).json() == {"email_enabled":True}
            app.dependency_overrides[current_user] = lambda: Principal(other, "attendee")
            assert client.get("/preferences").json() == {"email_enabled":False}
    finally:
        app.dependency_overrides.clear()


def test_opt_out_waits_for_inflight_submission(queued):
    repo, message, message_id = queued
    started, release, done = Event(), Event(), Event(); errors = []
    class Provider:
        def send(self, message):
            started.set(); assert release.wait(6); return "provider-id"
    def worker():
        try: email_delivery.process_one(DB, Provider(), lambda _: "send")
        except Exception as exc: errors.append(exc)
    def opt_out():
        try: repo.set_email_preference(message.user_id, False); done.set()
        except Exception as exc: errors.append(exc)
    send_thread = Thread(target=worker); send_thread.start()
    assert started.wait(5)
    preference_thread = Thread(target=opt_out); preference_thread.start()
    try:
        assert not done.wait(.3)
    finally:
        release.set(); send_thread.join(6); preference_thread.join(6)
    assert done.is_set() and not errors
    assert repo.email_preference(message.user_id) == {"email_enabled":False}
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT status FROM notification_email_delivery WHERE message_id=%s", (message_id,)).fetchone()[0] == "ACCEPTED"


def test_concurrent_opt_out_prevents_email_from_being_queued(user, monkeypatch):
    monkeypatch.setenv("NOTIFICATION_EMAIL_ENABLED", "true")
    repo = NotificationRepository(DB); repo.set_email_preference(user, True)
    item = message(user); finished = Event(); errors = []
    def sender():
        try: repo.send(item)
        except Exception as exc: errors.append(exc)
        finally: finished.set()
    with psycopg.connect(DB, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(user)))
        thread = Thread(target=sender); thread.start()
        try:
            assert not finished.wait(.3)
            conn.execute("UPDATE notification_email_preferences SET email_enabled=false WHERE user_id=%s", (user,))
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s,%s)", (USER_LOCK_NAMESPACE, user_lock_key(user)))
    thread.join(5)
    assert finished.is_set() and not errors
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT 1 FROM notification_messages WHERE message_key=%s", (item.message_key,)).fetchone()
        assert not conn.execute("""SELECT 1 FROM notification_email_delivery d JOIN notification_messages m USING(message_id)
            WHERE m.message_key=%s""", (item.message_key,)).fetchone()
