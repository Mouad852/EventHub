from pathlib import Path
from uuid import uuid4
import os
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from app.adapters.postgres_availability import PostgresAvailability

BASE = os.getenv("AVAILABILITY_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5433/eventhub_availability_test")

@pytest.fixture
def database():
    schema = "outbox_test_" + uuid4().hex
    with psycopg.connect(BASE, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    url = make_conninfo(BASE, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(url) as conn:
            for path in sorted((Path(__file__).resolve().parents[1]/"sql").glob("*.sql")):
                conn.execute(path.read_text(encoding="utf-8-sig"))
        yield url
    finally:
        with psycopg.connect(BASE, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_inventory_and_hold_changes_emit_versioned_snapshots(database):
    event, kind, order = uuid4(), uuid4(), uuid4()
    with psycopg.connect(database) as conn:
        conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')",(event,uuid4()))
    repo=PostgresAvailability(database)
    repo.add_inventory(kind,event,2,100,"MAD")
    hold=repo.create_hold(order,kind,1,event)
    repo.begin_payment(hold.hold_id)
    with psycopg.connect(database) as conn:
        inv=conn.execute("SELECT revision,payload FROM availability_outbox WHERE entity_type='inventory' ORDER BY revision").fetchall()
        snapshots=conn.execute("SELECT revision,payload FROM availability_outbox WHERE entity_type='hold' ORDER BY revision").fetchall()
        assert len(inv)==1 and inv[0][1]["capacity"]==2
        assert [row[0] for row in snapshots]==[1,2]
        assert [row[1]["status"] for row in snapshots]==["ACTIVE","PAYMENT_IN_PROGRESS"]
        conn.execute("DELETE FROM ticket_holds WHERE hold_id=%s",(hold.hold_id,))
        conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s",(kind,))
        deleted=conn.execute("SELECT entity_type,payload FROM availability_outbox WHERE payload @> '{\"deleted\":true}'::jsonb").fetchall()
        assert {row[0] for row in deleted}=={"hold","inventory"}
