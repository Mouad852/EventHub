import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.main import app
from app.observability import indicators, prometheus
from app.security import Principal, current_user

DB = os.getenv("ORDERS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test")

def test_mature_cohorts_count_success_failure_decline_and_unresolved():
    # Fixed reference time keeps this independent of other tests' real events.
    now = datetime(2042, 1, 2, tzinfo=timezone.utc)
    ids = [uuid4() for _ in range(6)]
    def event(conn, order_id, seq, kind, seconds_ago):
        conn.execute("INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload,occurred_at) VALUES (%s,%s,%s,%s,1,%s,%s)",
                     (uuid4(),order_id,seq,kind,Jsonb({}),now-timedelta(seconds=seconds_ago)))
    try:
        with psycopg.connect(DB) as conn:
            event(conn,ids[0],1,"OrderCreated",200); event(conn,ids[0],2,"PaymentStarted",180); event(conn,ids[0],3,"PaymentSucceeded",170); event(conn,ids[0],4,"OrderConfirmed",100)
            event(conn,ids[1],1,"OrderCreated",200); event(conn,ids[1],2,"PaymentStarted",180); event(conn,ids[1],3,"PaymentDeclined",170)
            event(conn,ids[2],1,"OrderCreated",200); event(conn,ids[2],2,"PaymentStarted",180); event(conn,ids[2],3,"PaymentSucceeded",140); event(conn,ids[2],4,"OrderConfirmed",60)
            event(conn,ids[3],1,"OrderCreated",30); event(conn,ids[3],2,"PaymentStarted",20)
            event(conn,ids[4],1,"OrderCreated",90000)
            event(conn,ids[5],1,"OrderCreated",200); event(conn,ids[5],2,"PaymentStarted",180)
        report = indicators(DB, now)
        assert (report["booking"]["good"],report["booking"]["total"]) == (1,4)
        assert (report["payment"]["good"],report["payment"]["total"]) == (2,4)
        assert 'eventhub_sli_cohort_total{sli="booking"} 4' in prometheus(report)
    finally:
        with psycopg.connect(DB) as conn:
            conn.execute("DELETE FROM order_events WHERE order_id = ANY(%s)", (ids,))
            conn.execute("DELETE FROM order_outbox WHERE order_id = ANY(%s)", (ids,))

def test_empty_cohort_is_not_reported_as_healthy():
    report = indicators(DB, datetime(2050,1,1,tzinfo=timezone.utc))
    assert report["booking"]["ratio"] is None
    assert report["payment"]["ratio"] is None
    assert 'eventhub_sli_ratio{sli="booking"}' not in prometheus(report)

def test_slos_require_admin_and_metrics_require_internal_key(monkeypatch):
    client = TestClient(app)
    app.dependency_overrides[current_user] = lambda: Principal(uuid4(), "attendee")
    try:
        assert client.get("/admin/slos").status_code == 403
        monkeypatch.setenv("EVENTHUB_INTERNAL_KEY", "test-secret")
        assert client.get("/internal/metrics").status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_metrics_support_separate_scrape_token_without_granting_internal_access(monkeypatch):
    import app.main as main
    monkeypatch.setenv("EVENTHUB_INTERNAL_KEY", "service-key")
    monkeypatch.setenv("PROMETHEUS_METRICS_TOKEN", "scrape-key")
    monkeypatch.setattr(main, "sli_report", lambda: {"booking":{"good":0,"total":0,"ratio":None},"payment":{"good":0,"total":0,"ratio":None},"sagas_needing_review":0})
    client = TestClient(app)
    assert client.get("/internal/metrics").status_code == 403
    assert client.get("/internal/metrics", headers={"Authorization":"Bearer wrong"}).status_code == 403
    assert client.get("/internal/metrics", headers={"Authorization":"Bearer scrape-key"}).status_code == 200
    assert client.get("/internal/metrics", headers={"X-Internal-Key":"service-key"}).status_code == 200
    assert client.get(f"/internal/orders/{uuid4()}", headers={"Authorization":"Bearer scrape-key"}).status_code == 403
