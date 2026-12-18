from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import os
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from fastapi.testclient import TestClient
from app.main import app, projector
from app.projection import DashboardProjection
from app.security import Principal, current_user

BASE = os.getenv("DASHBOARD_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5437/eventhub_dashboard_test")

@pytest.fixture
def projection():
    schema = "projection_test_" + uuid4().hex
    with psycopg.connect(BASE, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {} ").format(sql.Identifier(schema)))
    url = make_conninfo(BASE, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(url) as conn:
            conn.execute((Path(__file__).resolve().parents[1]/"sql"/"001_projection.sql").read_text(encoding="utf-8-sig"))
        yield DashboardProjection(url)
    finally:
        with psycopg.connect(BASE, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def order_event(order, revision, kind, payload):
    return {"event_id":str(uuid4()),"source":"orders","entity_id":str(order),"revision":revision,"event_type":kind,"schema_version":1,"payload":payload}


def snapshot(kind, entity, revision, payload):
    return {"event_id":f"test:{uuid4()}","source":"availability","entity_id":str(entity),"revision":revision,"event_type":kind,"schema_version":1,"payload":payload}


def test_out_of_order_delivery_deduplication_and_refund(projection):
    event, order, ticket_type, hold = uuid4(), uuid4(), uuid4(), uuid4()
    created = order_event(order,1,"OrderCreated",{"event_id":str(event),"quantity":2})
    held = order_event(order,2,"HoldAcquired",{"unit_price_minor":500,"currency":"MAD"})
    confirmed = order_event(order,3,"OrderConfirmed",{})
    inventory = snapshot("inventory",ticket_type,1,{"ticket_type_id":str(ticket_type),"event_id":str(event),"capacity":5})
    active = snapshot("hold",hold,1,{"hold_id":str(hold),"ticket_type_id":str(ticket_type),"quantity":2,"status":"ACTIVE","expires_at":(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()})
    sold = snapshot("hold",hold,2,{**active["payload"],"status":"SOLD"})
    for msg in (confirmed,created,held,inventory,sold,active,created): projection.apply(msg)
    value = projection.get_event(event)
    assert (value["tickets_sold"],value["remaining_capacity"],value["unpriced_orders"]) == (2,3,0)
    assert value["revenue_by_currency"] == [{"currency":"MAD","amount_minor":1000}]
    projection.apply(order_event(order,4,"CancellationRequested",{}))
    projection.apply(order_event(order,5,"TicketsCancelled",{}))
    projection.apply(order_event(order,6,"RefundSucceeded",{}))
    projection.apply(snapshot("hold",hold,3,{**active["payload"],"status":"RELEASED"}))
    value = projection.get_event(event)
    assert value["tickets_sold"] == 0 and value["remaining_capacity"] == 5 and value["revenue_by_currency"] == []


def test_missing_historical_price_is_explicit(projection):
    event, order = uuid4(), uuid4()
    for msg in (order_event(order,1,"OrderCreated",{"event_id":str(event),"quantity":1}), order_event(order,2,"HoldAcquired",{"hold_id":str(uuid4())}), order_event(order,3,"OrderConfirmed",{})): projection.apply(msg)
    value = projection.get_event(event)
    assert value["tickets_sold"] == 1 and value["unpriced_orders"] == 1 and value["revenue_by_currency"] == []


def test_replays_compensated_unconfirmed_order(projection):
    event, order = uuid4(), uuid4()
    entries = [("OrderCreated",{"event_id":str(event),"quantity":1}), ("HoldAcquired",{"unit_price_minor":500,"currency":"MAD"}),
               ("PaymentStarted",{}), ("PaymentSucceeded",{}), ("BookingCompensationStarted",{}),
               ("TicketsCancelled",{}), ("RefundSucceeded",{}), ("OrderCancelled",{})]
    events = [order_event(order,index,name,payload) for index,(name,payload) in enumerate(entries,1)]
    projection.rebuild(lambda: events)
    assert projection.get_event(event)["tickets_sold"] == 0
    assert projection.get_event(event)["revenue_by_currency"] == []


def test_rebuild_rolls_back_on_invalid_event_and_matches_replay(projection):
    event, order = uuid4(), uuid4()
    events = [order_event(order,1,"OrderCreated",{"event_id":str(event),"quantity":1}),order_event(order,2,"HoldAcquired",{"unit_price_minor":100,"currency":"MAD"}),order_event(order,3,"OrderConfirmed",{})]
    for item in events: projection.apply(item)
    before = projection.get_event(event)
    with pytest.raises(ValueError): projection.rebuild(lambda: events + [{"broken":True}])
    assert projection.get_event(event) == before
    assert projection.rebuild(lambda: list(reversed(events))) == 3
    assert projection.get_event(event) == before


def test_redaction_and_deleted_snapshots_ignore_late_messages(projection):
    event, order, kind = uuid4(),uuid4(),uuid4()
    projection.apply(order_event(order,2147483647,"OrderRedacted",{}))
    projection.apply(snapshot("inventory",kind,2,{"ticket_type_id":str(kind),"event_id":str(event),"deleted":True}))
    projection.apply(order_event(order,1,"OrderCreated",{"event_id":str(event),"quantity":1}))
    projection.apply(order_event(order,2,"OrderConfirmed",{}))
    projection.apply(snapshot("inventory",kind,1,{"ticket_type_id":str(kind),"event_id":str(event),"capacity":2}))
    assert projection.get_event(event)["capacity"] == 0
    assert projection.get_event(event)["tickets_sold"] == 0


def test_duplicate_id_with_changed_payload_is_rejected(projection):
    event, order=uuid4(),uuid4()
    msg=order_event(order,1,"OrderCreated",{"event_id":str(event),"quantity":1})
    projection.apply(msg)
    with pytest.raises(ValueError, match="Event ID"):
        projection.apply({**msg,"payload":{"event_id":str(event),"quantity":2}})


def test_dashboard_requires_event_owner_or_admin(projection, monkeypatch):
    event, owner=uuid4(),uuid4()
    monkeypatch.setenv("ORDERS_URL","http://orders")
    monkeypatch.setenv("AVAILABILITY_URL","http://availability")
    monkeypatch.setattr("app.main.source_get", lambda _: {"organizer_id":str(owner)})
    app.dependency_overrides[projector] = lambda: projection
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(),"organizer")
    try:
        with TestClient(app) as client:
            assert client.get(f"/events/{event}").status_code == 403
            assert client.post("/rebuild").status_code == 403
            app.dependency_overrides[current_user] = lambda: Principal(owner,"organizer")
            assert client.get(f"/events/{event}").status_code == 200
    finally:
        app.dependency_overrides.clear()
