"""The local seed helper must resume a partial run without duplicating data."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import seed_demo_event as seed_script


class FakeServices:
    def __init__(self):
        self.event = None
        self.tickets = []
        self.writes = []

    def call(self, port, path, body=None, headers=None):
        if path.startswith("/my/events?"):
            return [dict(self.event)] if self.event else []
        if path == "/events":
            self.event = {**body, "event_id": str(uuid4()), "status": "DRAFT"}
            self.writes.append("create")
            return dict(self.event)
        if path.endswith("/ticket-types"):
            if body is not None:
                self.writes.append("ticket")
                self.tickets.append(dict(body))
                return dict(body)
            return list(self.tickets)
        if path.endswith("/transitions/submit"):
            self.writes.append("submit")
            self.event["status"] = "PENDING"
            return dict(self.event)
        if path.endswith("/transitions/approve"):
            self.writes.append("approve")
            self.event["status"] = "PUBLISHED"
            return dict(self.event)
        raise AssertionError(f"Unexpected API call: {path}")


def test_repeated_seed_reuses_published_event(monkeypatch):
    fake = FakeServices()
    monkeypatch.setattr(seed_script, "call", fake.call)
    first = seed_script.seed("organizer-token", "admin-token")
    second = seed_script.seed("organizer-token", "admin-token")
    assert first["event_id"] == second["event_id"]
    assert fake.writes == ["create", "ticket", "submit", "approve"]


def test_seed_resumes_existing_draft_without_duplicating_ticket(monkeypatch):
    fake = FakeServices()
    fake.event = {"event_id": str(uuid4()), "title": seed_script.TITLE,
                  "description": seed_script.MARKER, "status": "DRAFT",
                  "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}
    fake.tickets = [{"name": "General admission"}]
    monkeypatch.setattr(seed_script, "call", fake.call)
    assert seed_script.seed("organizer-token", "admin-token")["status"] == "PUBLISHED"
    assert fake.writes == ["submit", "approve"]


def test_seed_does_not_modify_cancelled_or_expired_event(monkeypatch):
    fake = FakeServices()
    fake.event = {"event_id": str(uuid4()), "title": seed_script.TITLE,
                  "description": seed_script.MARKER, "status": "CANCELLED",
                  "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}
    monkeypatch.setattr(seed_script, "call", fake.call)
    with pytest.raises(RuntimeError, match="manual review"):
        seed_script.seed("organizer-token", "admin-token")
    fake.event["status"] = "PUBLISHED"
    fake.event["starts_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with pytest.raises(RuntimeError, match="date"):
        seed_script.seed("organizer-token", "admin-token")
    assert fake.writes == []
