"""Exercise simulated notifications with real local services and disposable data."""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import psycopg
from smoke_auth import admin_token, bearer, call, clean_users, create_user

def db(port, name):
    return f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/eventhub_{name}"

def wait_for(predicate, label, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.3)
    raise TimeoutError(label)

event_id = order_id = None
users = []
try:
    organizer, org = create_user("organizer"); users.append(organizer)
    attendee, token = create_user("attendee"); users.append(attendee)
    other, other_token = create_user("attendee"); users.append(other)
    admin = admin_token()
    details = {"title":"Notification smoke", "description":"", "venue":"Room", "city":"Rabat", "category":"Workshop", "starts_at":(datetime.now(timezone.utc)+timedelta(days=3)).isoformat()}
    event = call(8001,"/events",details,bearer(org))
    event_id = UUID(event["event_id"])
    ticket = call(8001,f"/events/{event_id}/ticket-types",{"name":"General","capacity":2,"price_minor":500,"currency":"MAD"},bearer(org))
    call(8001,f"/events/{event_id}/transitions/submit",{},bearer(org))
    call(8001,f"/events/{event_id}/transitions/approve",{},bearer(admin))
    trace_id = uuid4().hex if os.getenv("EVENTHUB_TRACE_SMOKE") == "1" else None
    trace_headers = {"traceparent":f"00-{trace_id}-{uuid4().hex[:16]}-01"} if trace_id else {}
    order = call(8000,"/orders",{"event_id":str(event_id),"ticket_type_id":ticket["ticket_type_id"],"quantity":1},{**bearer(token),**trace_headers,"Idempotency-Key":str(uuid4())})
    order_id = UUID(order["order_id"])
    def kinds():
        return [item["kind"] for item in call(8006,"/messages",headers=bearer(token)) if item["order_id"] == str(order_id)]
    wait_for(lambda: "confirmation" in kinds(), "confirmation notification")
    if trace_id:
        expected = {"eventhub-orders", "eventhub-booking-worker", "eventhub-availability", "eventhub-payments", "eventhub-tickets", "eventhub-orders-outbox", "eventhub-notification-function"}
        def trace_complete():
            try:
                with urlopen(f"http://127.0.0.1:16686/api/traces/{trace_id}", timeout=5) as response:
                    traces = json.load(response).get("data", [])
                services = {item["serviceName"] for trace in traces for item in trace["processes"].values()}
                return expected <= services
            except (HTTPError, URLError, TimeoutError):
                return False
        wait_for(trace_complete, "complete booking-to-function trace", timeout=75)
        print("PASS: one trace includes order, booking worker, availability, payment, ticket, outbox, and notification function")
        print(f"Open the synthetic trace: http://127.0.0.1:16686/trace/{trace_id}")
    assert call(8006,"/messages",headers=bearer(other_token)) == []
    def reminder_exists():
        with psycopg.connect(db(5438,"notifications")) as conn:
            return bool(conn.execute("SELECT 1 FROM notification_reminders WHERE order_id=%s",(order_id,)).fetchone())
    wait_for(reminder_exists, "scheduled reminder")
    assert "reminder" not in kinds()
    details["starts_at"] = (datetime.now(timezone.utc)+timedelta(hours=12)).isoformat()
    req = Request(f"http://127.0.0.1:8001/events/{event_id}", data=json.dumps(details).encode(), method="PUT", headers={"Content-Type":"application/json",**bearer(org)})
    with urlopen(req, timeout=8):
        pass
    wait_for(lambda: "reminder" in kinds(), "reminder after moving event earlier", timeout=75)
    call(8000,f"/orders/{order_id}/cancel",{},bearer(token))
    wait_for(lambda: "cancellation" in kinds(), "cancellation notification")
    assert sorted(kinds()) == ["cancellation","confirmation","reminder"]
    print("PASS: confirmation, earlier rescheduling, reminder, cancellation, and user isolation")
finally:
    if order_id:
        with psycopg.connect(db(5432,"orders")) as c:
            c.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE",(order_id,)); c.execute("DELETE FROM booking_sagas WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_events WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_requests WHERE order_id=%s",(order_id,))
        with psycopg.connect(db(5435,"tickets")) as c:
            c.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM ticket_index WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM ticket_issuances WHERE order_id=%s",(order_id,))
        with psycopg.connect(db(5434,"payments")) as c:
            c.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM charges WHERE order_id=%s",(order_id,))
    if event_id:
        with psycopg.connect(db(5433,"availability")) as c:
            c.execute("DELETE FROM event_cancellation_jobs WHERE event_id=%s",(event_id,)); c.execute("DELETE FROM ticket_holds WHERE ticket_type_id IN (SELECT ticket_type_id FROM ticket_inventory WHERE event_id=%s)",(event_id,)); c.execute("DELETE FROM ticket_inventory WHERE event_id=%s",(event_id,)); c.execute("DELETE FROM events WHERE event_id=%s",(event_id,))
    clean_users(users)
