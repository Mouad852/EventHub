from pathlib import Path
from uuid import uuid4
import json
import os
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
import pytest
from app.outbox_relay import publish_one

BASE = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")

@pytest.fixture
def database():
    schema = "outbox_test_" + uuid4().hex
    with psycopg.connect(BASE, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    url = make_conninfo(BASE, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(url) as conn:
            for name in ("001_order_events.sql","004_order_outbox.sql"):
                conn.execute((Path(__file__).resolve().parents[1]/"sql"/name).read_text(encoding="utf-8-sig"))
        yield url
    finally:
        with psycopg.connect(BASE, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


class Channel:
    def __init__(self, fail=False):
        self.fail, self.messages = fail, []
    def basic_publish(self, **kwargs):
        if self.fail: raise RuntimeError("broker offline")
        self.messages.append(json.loads(kwargs["body"]))


def test_outbox_is_atomic_sanitized_and_retries_after_publish_failure(database):
    order, event_id, attendee = uuid4(), uuid4(), uuid4()
    with pytest.raises(RuntimeError):
        with psycopg.connect(database) as conn:
            conn.execute("INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,1,'OrderCreated',1,%s)", (event_id,order,Jsonb({"attendee_id":str(attendee),"event_id":str(uuid4()),"quantity":1})))
            raise RuntimeError("rollback")
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT count(*) FROM order_outbox").fetchone()[0] == 0
        conn.execute("INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,1,'OrderCreated',1,%s)", (event_id,order,Jsonb({"attendee_id":str(attendee),"event_id":str(uuid4()),"quantity":1})))
    with pytest.raises(RuntimeError): publish_one(database,"orders",Channel(fail=True))
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT published_at FROM order_outbox WHERE event_id=%s",(event_id,)).fetchone()[0] is None
    channel=Channel()
    assert publish_one(database,"orders",channel)
    assert not publish_one(database,"orders",channel)
    assert "attendee_id" not in channel.messages[0]["payload"]
    assert channel.messages[0]["event_id"] == str(event_id)
    with psycopg.connect(database) as conn:
        conn.execute("DELETE FROM order_events WHERE order_id=%s", (order,))
        redaction = conn.execute("SELECT event_type,revision,payload FROM order_outbox WHERE order_id=%s AND event_type='OrderRedacted'", (order,)).fetchone()
        assert redaction == ("OrderRedacted", 2147483647, {})
