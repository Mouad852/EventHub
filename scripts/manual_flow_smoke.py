"""Development smoke scenario for manually coordinated services, not the full booking saga."""
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4
import psycopg
from smoke_auth import INTERNAL_KEY, admin_token, bearer

availability_db = os.getenv("AVAILABILITY_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5433/eventhub_availability")
payment_db = os.getenv("PAYMENTS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5434/eventhub_payments")
tickets_db = os.getenv("TICKETS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5435/eventhub_tickets")
ticket_type, order_id, event_id, key = uuid4(), uuid4(), uuid4(), str(uuid4())
admin = admin_token()


def post(port, path, body, headers=None):
    request = Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json", "X-Internal-Key": INTERNAL_KEY, **bearer(admin), **(headers or {})})
    with urlopen(request, timeout=8) as response:
        return json.load(response)


try:
    with psycopg.connect(availability_db) as conn:
        conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')", (event_id,uuid4()))
        conn.execute("INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency) VALUES (%s,%s,1,250,%s)", (ticket_type, event_id, "MAD"))
    hold = post(8001, "/holds", {"order_id": str(order_id), "ticket_type_id": str(ticket_type), "quantity": 1})
    post(8001, f"/holds/{hold['hold_id']}/begin-payment", {})
    charge = post(8002, "/charges", {"order_id": str(order_id), "amount_minor": 250, "currency": "MAD"}, {"Idempotency-Key": key})
    assert post(8001, f"/holds/{hold['hold_id']}/commit", {"charge_id": charge["charge_id"]})["status"] == "SOLD"
    tickets = post(8003, "/issues", {"hold_id": hold["hold_id"]})
    assert tickets == post(8003, "/issues", {"hold_id": hold["hold_id"]})
    with urlopen(Request(f"http://127.0.0.1:8003/tickets/{tickets[0]['ticket_id']}/download", headers=bearer(admin)), timeout=8) as response:
        assert tickets[0]["code"] in response.read().decode()
    assert post(8003, "/check-in", {"code": tickets[0]["code"]})["status"] == "CHECKED_IN"
    try:
        post(8003, "/check-in", {"code": tickets[0]["code"]})
        raise AssertionError("Second check-in unexpectedly succeeded")
    except HTTPError as exc:
        if exc.code != 409:
            raise
    print("PASS: reservation, payment, ticket download, and one-time check-in")
finally:
    with psycopg.connect(tickets_db) as conn:
        conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order_id,))
        conn.execute("DELETE FROM ticket_index WHERE order_id=%s", (order_id,))
        conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s", (order_id,))
    with psycopg.connect(availability_db) as conn:
        conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket_type,))
        conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket_type,))
        conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))
    with psycopg.connect(payment_db) as conn:
        conn.execute("DELETE FROM charges WHERE idempotency_key=%s", (key,))
