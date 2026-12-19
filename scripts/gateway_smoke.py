"""Exercise public APIs through the gateway using disposable local records."""
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4
import psycopg
from smoke_auth import CONFIG, INTERNAL_KEY, bearer, clean_users

BASE = "http://127.0.0.1:8088"
DB = lambda port, name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/eventhub_{name}"
event_id = order_id = None
users = []

def call(path, body=None, headers=None):
    request = Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                      method="POST" if body is not None else "GET", headers={"Content-Type":"application/json", **(headers or {})})
    with urlopen(request, timeout=10) as response:
        return json.load(response), response.headers

def rejected(path, expected, headers=None):
    try:
        call(path, headers=headers)
    except HTTPError as exc:
        assert exc.code == expected, f"{path} returned {exc.code}"
        return
    raise AssertionError(f"{path} unexpectedly succeeded")

def create_user(role):
    email, password = f"gateway-{uuid4()}@example.test", secrets.token_urlsafe(24)
    user, _ = call("/api/identity/register", {"email":email,"password":password,"display_name":"Gateway test","role":role})
    users.append(user["user_id"])
    session, _ = call("/api/identity/login", {"email":email,"password":password})
    return session["access_token"]

def wait_for(predicate, label, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.3)
    raise TimeoutError(label)

try:
    assert call("/health/live")[0]["status"] == "alive"
    rejected("/api/orders/internal/metrics", 404, {"X-Internal-Key":INTERNAL_KEY})
    rejected("/api/orders/%69nternal/metrics", 404, {"X-Internal-Key":INTERNAL_KEY})
    rejected(f"/api/availability/holds/{uuid4()}", 403, {"X-Internal-Key":INTERNAL_KEY})
    rejected("/api/payments/health/live", 404)
    rejected("/api/unknown/health/live", 404)
    organizer, attendee, other = create_user("organizer"), create_user("attendee"), create_user("attendee")
    admin = call("/api/identity/login", {"email":CONFIG["IDENTITY_ADMIN_EMAIL"],"password":CONFIG["IDENTITY_ADMIN_PASSWORD"]})[0]["access_token"]
    event = call("/api/availability/events", {"title":"Gateway test","description":"","venue":"Room","city":"Rabat","category":"Workshop","starts_at":(datetime.now(timezone.utc)+timedelta(days=3)).isoformat()}, bearer(organizer))[0]
    event_id = UUID(event["event_id"])
    ticket = call(f"/api/availability/events/{event_id}/ticket-types", {"name":"General","capacity":2,"price_minor":500,"currency":"MAD"}, bearer(organizer))[0]
    assert any(item["event_id"] == str(event_id) for item in call("/api/availability/my/events", headers=bearer(organizer))[0])
    rejected("/api/availability/admin/events", 403, bearer(organizer))
    call(f"/api/availability/events/{event_id}/transitions/submit", {}, bearer(organizer))
    assert any(item["event_id"] == str(event_id) for item in call("/api/availability/admin/events?status=PENDING", headers=bearer(admin))[0])
    call(f"/api/availability/events/{event_id}/transitions/approve", {}, bearer(admin))
    found = call("/api/availability/events?city=Rabat&category=Workshop")[0]
    assert any(item["event_id"] == str(event_id) for item in found)
    trace_id = uuid4().hex
    traceparent = f"00-{trace_id}-{uuid4().hex[:16]}-01"
    order, response_headers = call("/api/orders/orders", {"event_id":str(event_id),"ticket_type_id":ticket["ticket_type_id"],"quantity":1}, {**bearer(attendee),"Idempotency-Key":str(uuid4()),"traceparent":traceparent})
    order_id = UUID(order["order_id"])
    location = response_headers["Location"]
    assert location == f"/api/orders/orders/{order_id}", location
    wait_for(lambda: call(location, headers=bearer(attendee))[0]["status"] == "CONFIRMED", "order confirmation")
    assert any(item["order_id"] == str(order_id) for item in call("/api/orders/orders", headers=bearer(attendee))[0])
    assert not any(item["order_id"] == str(order_id) for item in call("/api/orders/orders", headers=bearer(other))[0])
    rejected(location, 403, bearer(other))
    issued = call(f"/api/tickets/orders/{order_id}/tickets", headers=bearer(attendee))[0]
    assert len(issued) == 1 and issued[0]["status"] == "ISSUED"
    download = f"/api/tickets/tickets/{issued[0]['ticket_id']}/download"
    rejected(download, 403, bearer(other))
    with urlopen(Request(BASE + download, headers=bearer(attendee)), timeout=10) as response:
        assert str(issued[0]["ticket_id"]) in response.read().decode("utf-8")
        assert response.headers["Cache-Control"] == "no-store"
    wait_for(lambda: call(f"/api/dashboard/events/{event_id}", headers=bearer(organizer))[0]["tickets_sold"] == 1, "dashboard projection")
    wait_for(lambda: any(item["order_id"] == str(order_id) and item["kind"] == "confirmation" for item in call("/api/notifications/messages", headers=bearer(attendee))[0]), "confirmation message")
    def trace_arrived():
        try:
            with urlopen(f"http://127.0.0.1:16686/api/traces/{trace_id}", timeout=5) as response:
                traces = json.load(response).get("data", [])
            services = {item["serviceName"] for trace in traces for item in trace["processes"].values()}
            return {"eventhub-orders", "eventhub-booking-worker", "eventhub-notification-function"} <= services
        except (HTTPError, OSError, TimeoutError):
            return False
    wait_for(trace_arrived, "trace propagation through gateway")
    print("PASS: gateway booking, tickets, dashboard, notifications, tracing, routing and access controls")
finally:
    if order_id:
        with psycopg.connect(DB(5432,"orders")) as c:
            c.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE",(order_id,)); c.execute("DELETE FROM booking_sagas WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_events WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_requests WHERE order_id=%s",(order_id,))
        with psycopg.connect(DB(5435,"tickets")) as c:
            c.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM ticket_index WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM ticket_issuances WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM ticket_issuance_blocks WHERE order_id=%s",(order_id,))
        with psycopg.connect(DB(5434,"payments")) as c:
            c.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM charges WHERE order_id=%s",(order_id,))
    if event_id:
        with psycopg.connect(DB(5433,"availability")) as c:
            c.execute("DELETE FROM event_cancellation_jobs WHERE event_id=%s",(event_id,)); c.execute("DELETE FROM ticket_holds WHERE ticket_type_id IN (SELECT ticket_type_id FROM ticket_inventory WHERE event_id=%s)",(event_id,)); c.execute("DELETE FROM ticket_inventory WHERE event_id=%s",(event_id,)); c.execute("DELETE FROM events WHERE event_id=%s",(event_id,))
    clean_users(users)
