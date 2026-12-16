"""Verify cross-service access control using disposable local accounts and data."""
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from uuid import UUID, uuid4
import psycopg
from smoke_auth import admin_token, bearer, call, clean_users, create_user

DB=lambda port,name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/{name}"
odb,adb,pdb,tdb=DB(5432,"eventhub_orders"),DB(5433,"eventhub_availability"),DB(5434,"eventhub_payments"),DB(5435,"eventhub_tickets")
event_id=order_id=None
users=[]

def denied(expected, operation):
    try:
        operation()
    except HTTPError as exc:
        assert exc.code==expected, f"expected {expected}, got {exc.code}"
    else:
        raise AssertionError(f"Expected HTTP {expected}")

try:
    organizer,org=create_user("organizer"); users.append(organizer)
    other_organizer,other_org=create_user("organizer"); users.append(other_organizer)
    attendee,token=create_user("attendee"); users.append(attendee)
    other_attendee,other_token=create_user("attendee"); users.append(other_attendee)
    admin=admin_token()
    details={"title":"Access test","description":"","venue":"Room","city":"Rabat","category":"Workshop","starts_at":(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()}
    denied(401,lambda:call(8001,"/events",details))
    denied(403,lambda:call(8001,"/events",details,bearer(token)))
    event_id=UUID(call(8001,"/events",details,bearer(org))["event_id"])
    denied(403,lambda:call(8001,f"/events/{event_id}/transitions/cancel",{},bearer(other_org)))
    ticket=call(8001,f"/events/{event_id}/ticket-types",{"name":"General","capacity":1,"price_minor":250,"currency":"MAD"},bearer(org))
    call(8001,f"/events/{event_id}/transitions/submit",{},bearer(org))
    denied(403,lambda:call(8001,f"/events/{event_id}/transitions/approve",{},bearer(org)))
    call(8001,f"/events/{event_id}/transitions/approve",{},bearer(admin))
    order=call(8000,"/orders",{"event_id":str(event_id),"ticket_type_id":ticket["ticket_type_id"],"quantity":1},{**bearer(token),"Idempotency-Key":str(uuid4())})
    order_id=UUID(order["order_id"])
    denied(403,lambda:call(8000,f"/orders/{order_id}",headers=bearer(other_token)))
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        if call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CONFIRMED": break
        time.sleep(.25)
    else: raise TimeoutError("Order did not complete")
    issued=call(8003,f"/orders/{order_id}/tickets",headers=bearer(token))[0]
    denied(403,lambda:call(8003,f"/tickets/{issued['ticket_id']}",headers=bearer(other_token)))
    denied(403,lambda:call(8003,"/check-in",{"code":issued["code"]},bearer(other_org)))
    denied(403,lambda:call(8003,"/check-in",{"code":issued["code"]},bearer(token)))
    assert call(8003,"/check-in",{"code":issued["code"]},bearer(org))["status"]=="CHECKED_IN"
    denied(403,lambda:call(8002,"/charges",{"order_id":str(uuid4()),"amount_minor":1,"currency":"MAD"},{"Idempotency-Key":str(uuid4())}))
    call(8004,f"/admin/users/{attendee}/block",{},bearer(admin))
    denied(401,lambda:call(8000,f"/orders/{order_id}",headers=bearer(token)))
    denied(401,lambda:call(8003,f"/tickets/{issued['ticket_id']}",headers=bearer(token)))
    print("PASS: identity, roles, ownership, internal access and blocked-session enforcement")
finally:
    if order_id:
        with psycopg.connect(odb) as c:
            c.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE",(order_id,)); c.execute("DELETE FROM booking_sagas WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_events WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_requests WHERE order_id=%s",(order_id,))
        with psycopg.connect(tdb) as c:
            c.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM ticket_index WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM ticket_issuances WHERE order_id=%s",(order_id,))
        with psycopg.connect(pdb) as c:
            c.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM charges WHERE order_id=%s",(order_id,))
    if event_id:
        with psycopg.connect(adb) as c:
            c.execute("DELETE FROM event_cancellation_jobs WHERE event_id=%s",(event_id,)); c.execute("DELETE FROM ticket_holds WHERE ticket_type_id IN (SELECT ticket_type_id FROM ticket_inventory WHERE event_id=%s)",(event_id,)); c.execute("DELETE FROM ticket_inventory WHERE event_id=%s",(event_id,)); c.execute("DELETE FROM events WHERE event_id=%s",(event_id,))
    clean_users(users)
