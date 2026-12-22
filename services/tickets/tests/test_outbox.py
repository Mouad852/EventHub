import json
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.outbox_relay import publish_one
from test_tickets import DB, context


def test_ticket_outbox_never_publishes_ticket_code_and_retries(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    repo.check_in(ticket.code)
    with psycopg.connect(DB) as conn:
        rows = conn.execute("SELECT event_id,event_type,payload FROM ticket_outbox WHERE ticket_id=%s ORDER BY revision", (ticket.ticket_id,)).fetchall()
    assert [(kind,payload) for _,kind,payload in rows] == [("TicketIssued",{"order_id":str(order)}),("TicketCheckedIn",{})]
    class Channel:
        def __init__(self): self.calls = []; self.fail = True
        def basic_publish(self, **kwargs):
            self.calls.append(kwargs)
            if self.fail: raise RuntimeError("broker failure")
    channel = Channel()
    with pytest.raises(RuntimeError):
        publish_one(DB, channel, rows[0][0])
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT published_at FROM ticket_outbox WHERE event_id=%s", (rows[0][0],)).fetchone()[0] is None
    channel.fail = False
    assert publish_one(DB, channel, rows[0][0])
    message = json.loads(channel.calls[-1]["body"])
    assert message["source"] == "tickets" and message["payload"] == {"order_id":str(order)}
    assert ticket.code not in json.dumps(message)
    assert not publish_one(DB, channel, rows[0][0])


def test_ticket_redaction_removes_prior_outbox_payloads(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM ticket_events WHERE ticket_id=%s", (ticket.ticket_id,))
        rows = conn.execute("SELECT event_type,revision,payload FROM ticket_outbox WHERE ticket_id=%s", (ticket.ticket_id,)).fetchall()
    assert rows == [("TicketRedacted",2147483647,{})]


def test_ticket_event_and_outbox_roll_back_together(context):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    event_id = uuid4()
    with pytest.raises(RuntimeError):
        with psycopg.connect(DB) as conn:
            conn.execute("""INSERT INTO ticket_events(event_id,ticket_id,sequence_number,event_type,schema_version,payload)
                VALUES (%s,%s,2,'TicketCheckedIn',1,'{}'::jsonb)""", (event_id,ticket.ticket_id))
            raise RuntimeError("simulate rollback")
    with psycopg.connect(DB) as conn:
        assert not conn.execute("SELECT 1 FROM ticket_events WHERE event_id=%s", (event_id,)).fetchone()
        assert not conn.execute("SELECT 1 FROM ticket_outbox WHERE event_id=%s", (event_id,)).fetchone()


def test_ticket_projection_export_contains_no_codes(context, monkeypatch):
    repo, order, hold, charge = context
    ticket = repo.issue(order, hold, charge, 1)[0]
    monkeypatch.setenv("TICKETS_DATABASE_URL", DB)
    with TestClient(app) as client:
        response = client.get("/internal/projection/events")
    assert response.status_code == 200
    matching = [row for row in response.json() if row["entity_id"] == str(ticket.ticket_id)]
    assert len(matching) == 1 and matching[0]["payload"] == {"order_id":str(order)}
    assert ticket.code not in json.dumps(matching)
