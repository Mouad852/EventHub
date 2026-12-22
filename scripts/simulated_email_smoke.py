"""Exercise opted-in local email simulation with disposable local data only."""
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

import psycopg

from smoke_auth import admin_token, bearer, call, clean_users, create_user

DB = lambda port, name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/eventhub_{name}"


def wait_for(predicate, label, timeout=75):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(.3)
    raise TimeoutError(label)


def set_preference(token, enabled):
    req = Request("http://127.0.0.1:8006/preferences/email", method="PUT",
                  data=json.dumps({"email_enabled": enabled}).encode(),
                  headers={"Content-Type": "application/json", **bearer(token)})
    with urlopen(req, timeout=8) as response:
        assert json.load(response)["email_enabled"] is enabled


def main():
    event_id = None
    order_ids, users = [], []
    try:
        organizer, org = create_user("organizer"); users.append(organizer)
        attendee, token = create_user("attendee"); users.append(attendee)
        other, other_token = create_user("attendee"); users.append(other)
        admin = admin_token()
        set_preference(token, True)
        event = call(8001, "/events", {
            "title": "Simulated email test", "description": "", "venue": "Room", "city": "Rabat",
            "category": "Workshop", "starts_at": (datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),
        }, bearer(org))
        event_id = UUID(event["event_id"])
        ticket = call(8001, f"/events/{event_id}/ticket-types", {
            "name": "General", "capacity": 2, "price_minor": 500, "currency": "MAD",
        }, bearer(org))
        call(8001, f"/events/{event_id}/transitions/submit", {}, bearer(org))
        call(8001, f"/events/{event_id}/transitions/approve", {}, bearer(admin))

        def place_order():
            order = call(8000, "/orders", {"event_id": str(event_id), "ticket_type_id": ticket["ticket_type_id"], "quantity": 1},
                         {**bearer(token), "Idempotency-Key": str(uuid4())})
            order_ids.append(UUID(order["order_id"]))
            return order_ids[-1]

        def emails(order_id):
            return [item for item in call(8006, "/simulated-emails", headers=bearer(token))
                    if item["order_id"] == str(order_id)]

        first = place_order()
        wait_for(lambda: {"confirmation", "reminder"} <= {m["kind"] for m in emails(first)}, "simulated confirmation and reminder")
        assert call(8006, "/simulated-emails", headers=bearer(other_token)) == []
        call(8000, f"/orders/{first}/cancel", {}, bearer(token))
        wait_for(lambda: "cancellation" in {m["kind"] for m in emails(first)}, "simulated cancellation")
        assert sorted(m["kind"] for m in emails(first)) == ["cancellation", "confirmation", "reminder"]

        set_preference(token, False)
        second = place_order()
        wait_for(lambda: any(m["order_id"] == str(second) and m["kind"] == "confirmation"
                             for m in call(8006, "/messages", headers=bearer(token))), "opted-out in-app notification")
        assert emails(second) == []
        with psycopg.connect(DB(5438, "notifications")) as conn:
            assert conn.execute("""SELECT count(*) FROM notification_email_delivery d
                JOIN notification_messages m USING(message_id) WHERE m.order_id=%s""", (second,)).fetchone()[0] == 0
        print("PASS: simulated confirmation, reminder and cancellation; user isolation and opt-out")
    finally:
        for order_id in order_ids:
            with psycopg.connect(DB(5432, "orders")) as conn:
                conn.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE", (order_id,))
                conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_events WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order_id,))
            with psycopg.connect(DB(5435, "tickets")) as conn:
                conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order_id,))
                conn.execute("DELETE FROM ticket_index WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,))
            with psycopg.connect(DB(5434, "payments")) as conn:
                conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)", (order_id,))
                conn.execute("DELETE FROM charges WHERE order_id=%s", (order_id,))
            with psycopg.connect(DB(5438, "notifications")) as conn:
                for table in ("notification_messages", "notification_reminders", "notification_cancellations", "notification_redactions"):
                    conn.execute(f"DELETE FROM {table} WHERE order_id=%s", (order_id,))
        if event_id:
            with psycopg.connect(DB(5433, "availability")) as conn:
                conn.execute("DELETE FROM event_cancellation_jobs WHERE event_id=%s", (event_id,))
                conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id IN (SELECT ticket_type_id FROM ticket_inventory WHERE event_id=%s)", (event_id,))
                conn.execute("DELETE FROM ticket_inventory WHERE event_id=%s", (event_id,))
                conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))
        with psycopg.connect(DB(5438, "notifications")) as conn:
            for user_id in users:
                conn.execute("DELETE FROM notification_email_preferences WHERE user_id=%s", (user_id,))
        clean_users(users)


if __name__ == "__main__":
    main()
