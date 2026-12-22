"""Measure disposable live bookings against the local rolling SLI endpoints.

The endpoint reports the whole local rolling cohort, not only these bookings.
The script separately measures its own event timestamps and removes its records.
A small synthetic sample does not establish a production SLO.
"""
import argparse
import time
from uuid import UUID, uuid4

import psycopg

from smoke_auth import admin_token, bearer, call, clean_users, create_user

DB = lambda port, name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/eventhub_{name}"
ORDERS, AVAILABILITY, PAYMENTS, TICKETS = (
    DB(5432, "orders"), DB(5433, "availability"),
    DB(5434, "payments"), DB(5435, "tickets"),
)


def wait_until(predicate, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(1)
    raise TimeoutError("Timed out waiting for synthetic booking evidence")


def run(count=3):
    if not 1 <= count <= 50:
        raise ValueError("count must be between 1 and 50")
    event_id, ticket_type_id = uuid4(), uuid4()
    order_ids, users = [], []
    try:
        organizer, _ = create_user("organizer")
        users.append(organizer)
        attendee, attendee_token = create_user("attendee")
        users.append(attendee)
        admin = admin_token()
        with psycopg.connect(AVAILABILITY) as conn:
            conn.execute("""INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status)
                VALUES (%s,%s,'SLI demonstration','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')""",
                (event_id, organizer))
            conn.execute("""INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency)
                VALUES (%s,%s,%s,250,'MAD')""", (ticket_type_id, event_id, count))
        for _ in range(count):
            order = call(8000, "/orders", {"event_id": str(event_id), "ticket_type_id": str(ticket_type_id), "quantity": 1},
                         {**bearer(attendee_token), "Idempotency-Key": str(uuid4())})
            order_ids.append(UUID(order["order_id"]))
        for order_id in order_ids:
            def confirmed():
                status = call(8000, f"/orders/{order_id}", headers=bearer(attendee_token))["status"]
                if status == "CANCELLED":
                    raise AssertionError("Synthetic booking was unexpectedly cancelled")
                return status == "CONFIRMED"
            wait_until(confirmed, 60)

        def timings():
            with psycopg.connect(ORDERS) as conn:
                rows = conn.execute("""SELECT order_id,
                    EXTRACT(EPOCH FROM MIN(occurred_at) FILTER (WHERE event_type='OrderConfirmed')
                        - MIN(occurred_at) FILTER (WHERE event_type='OrderCreated')) AS booking_seconds,
                    EXTRACT(EPOCH FROM MIN(occurred_at) FILTER (WHERE event_type IN ('PaymentSucceeded','PaymentDeclined'))
                        - MIN(occurred_at) FILTER (WHERE event_type='PaymentStarted')) AS payment_seconds,
                    MIN(occurred_at) FILTER (WHERE event_type='OrderCreated') <= clock_timestamp()-interval '120 seconds' AS mature
                    FROM order_events WHERE order_id = ANY(%s) GROUP BY order_id""", (order_ids,)).fetchall()
            return rows if len(rows) == len(order_ids) and all(r[1] is not None and r[2] is not None and r[3] for r in rows) else None

        print("Synthetic bookings confirmed; waiting for the 120-second booking cohort window.", flush=True)
        rows = wait_until(timings, 180)
        report = call(8000, "/admin/slos", headers=bearer(admin))
        booking_good = sum(0 <= float(row[1]) <= 120 for row in rows)
        payment_good = sum(0 <= float(row[2]) <= 30 for row in rows)
        assert report["booking"]["total"] >= len(rows) and report["payment"]["total"] >= len(rows)
        print(f"Sample booking completion: {booking_good}/{len(rows)} within 120 seconds")
        print(f"Sample payment resolution: {payment_good}/{len(rows)} within 30 seconds")
        print(f"Sample booking durations (seconds): {', '.join(f'{float(row[1]):.3f}' for row in rows)}")
        print(f"Sample payment durations (seconds): {', '.join(f'{float(row[2]):.3f}' for row in rows)}")
        for name in ("booking", "payment"):
            item = report[name]
            print(f"Rolling {name} cohort: {item['good']}/{item['total']}; ratio={item['ratio']}")
        print("PASS: real local booking milestones appear in mature SLI cohorts; synthetic sample only")
    finally:
        for order_id in order_ids:
            with psycopg.connect(ORDERS) as conn:
                conn.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE", (order_id,))
                conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_events WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order_id,))
            with psycopg.connect(TICKETS) as conn:
                conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order_id,))
                conn.execute("DELETE FROM ticket_index WHERE order_id=%s", (order_id,))
                conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s", (order_id,))
            with psycopg.connect(PAYMENTS) as conn:
                conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)", (order_id,))
                conn.execute("DELETE FROM charges WHERE order_id=%s", (order_id,))
        with psycopg.connect(AVAILABILITY) as conn:
            conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket_type_id,))
            conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket_type_id,))
            conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))
        clean_users(users)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=3, help="Number of synthetic bookings (1 to 50; default: 3)")
    run(parser.parse_args().count)
