"""Authenticated event cancellation smoke test using disposable development data."""
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
import psycopg
from smoke_auth import admin_token, bearer, call, clean_users, create_user

DB=lambda port,name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/{name}"
odb,adb,pdb,tdb=DB(5432,"eventhub_orders"),DB(5433,"eventhub_availability"),DB(5434,"eventhub_payments"),DB(5435,"eventhub_tickets")
event_id=None
orders=[]
users=[]

def wait_for(predicate, timeout=55):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate(): return
        time.sleep(.25)
    raise TimeoutError("Timed out waiting for event workflow")

try:
    organizer, org_token=create_user("organizer"); users.append(organizer)
    admin=admin_token()
    event=call(8001,"/events",{"title":"Cancellation integration test","description":"test","venue":"Room","city":"Rabat","category":"Workshop","starts_at":(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()},bearer(org_token))
    event_id=UUID(event["event_id"])
    ticket=call(8001,f"/events/{event_id}/ticket-types",{"name":"General","capacity":2,"price_minor":500,"currency":"MAD"},bearer(org_token))
    call(8001,f"/events/{event_id}/transitions/submit",{},bearer(org_token))
    call(8001,f"/events/{event_id}/transitions/approve",{},bearer(admin))
    for _ in range(2):
        attendee, token=create_user("attendee"); users.append(attendee)
        order=call(8000,"/orders",{"event_id":str(event_id),"ticket_type_id":ticket["ticket_type_id"],"quantity":1},{**bearer(token),"Idempotency-Key":str(uuid4())})
        orders.append((UUID(order["order_id"]),token))
    wait_for(lambda: all(call(8000,f"/orders/{oid}",headers=bearer(token))["status"]=="CONFIRMED" for oid,token in orders))
    first=call(8003,f"/orders/{orders[0][0]}/tickets",headers=bearer(orders[0][1]))[0]
    call(8003,"/check-in",{"code":first["code"]},bearer(org_token))
    assert call(8001,f"/events/{event_id}/transitions/cancel",{},bearer(org_token))["status"]=="CANCELLED"
    wait_for(lambda: all(call(8000,f"/orders/{oid}",headers=bearer(token))["status"]=="CANCELLED" for oid,token in orders))
    def complete():
        with psycopg.connect(adb) as conn:
            return conn.execute("SELECT status FROM event_cancellation_jobs WHERE event_id=%s",(event_id,)).fetchone()[0]=="COMPLETED"
    wait_for(complete)
    for oid,token in orders:
        assert call(8003,f"/orders/{oid}/tickets",headers=bearer(token))[0]["status"]=="CANCELLED"
        with psycopg.connect(pdb) as conn:
            assert conn.execute("SELECT count(*) FROM refunds r JOIN charges c ON r.charge_id=c.charge_id WHERE c.order_id=%s",(oid,)).fetchone()[0]==1
        with psycopg.connect(adb) as conn:
            assert conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s",(oid,)).fetchone()[0]=="RELEASED"
    print("PASS: authenticated event cancellation, two refunds, including checked-in ticket")
finally:
    if event_id:
        with psycopg.connect(adb) as conn:
            conn.execute("SELECT event_id FROM event_cancellation_jobs WHERE event_id=%s FOR UPDATE",(event_id,)); conn.execute("DELETE FROM event_cancellation_jobs WHERE event_id=%s",(event_id,))
    for oid,_ in orders:
        with psycopg.connect(odb) as conn:
            conn.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE",(oid,)); conn.execute("DELETE FROM booking_sagas WHERE order_id=%s",(oid,)); conn.execute("DELETE FROM order_events WHERE order_id=%s",(oid,)); conn.execute("DELETE FROM order_requests WHERE order_id=%s",(oid,))
        with psycopg.connect(tdb) as conn:
            conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(oid,)); conn.execute("DELETE FROM ticket_index WHERE order_id=%s",(oid,)); conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s",(oid,))
        with psycopg.connect(pdb) as conn:
            conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(oid,)); conn.execute("DELETE FROM charges WHERE order_id=%s",(oid,))
    if event_id:
        with psycopg.connect(adb) as conn:
            conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id IN (SELECT ticket_type_id FROM ticket_inventory WHERE event_id=%s)",(event_id,)); conn.execute("DELETE FROM ticket_inventory WHERE event_id=%s",(event_id,)); conn.execute("DELETE FROM events WHERE event_id=%s",(event_id,))
    clean_users(users)
