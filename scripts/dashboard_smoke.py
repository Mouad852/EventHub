"""Verify dashboard messaging, refunds and replay with disposable local data."""
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
import psycopg
from smoke_auth import admin_token, bearer, call, clean_users, create_user

DB=lambda port,name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/{name}"
odb,adb,pdb,tdb,ddb=DB(5432,"eventhub_orders"),DB(5433,"eventhub_availability"),DB(5434,"eventhub_payments"),DB(5435,"eventhub_tickets"),DB(5437,"eventhub_dashboard")
event_id=order_id=None
users=[]

def wait_for(predicate, description, timeout=45):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate(): return
        time.sleep(.25)
    raise TimeoutError(description)

try:
    organizer,org=create_user("organizer"); users.append(organizer)
    attendee,token=create_user("attendee"); users.append(attendee)
    admin=admin_token()
    event=call(8001,"/events",{"title":"Dashboard smoke","description":"","venue":"Room","city":"Rabat","category":"Workshop","starts_at":(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()},bearer(org))
    event_id=UUID(event["event_id"])
    ticket=call(8001,f"/events/{event_id}/ticket-types",{"name":"General","capacity":2,"price_minor":500,"currency":"MAD"},bearer(org))
    call(8001,f"/events/{event_id}/transitions/submit",{},bearer(org))
    call(8001,f"/events/{event_id}/transitions/approve",{},bearer(admin))
    order=call(8000,"/orders",{"event_id":str(event_id),"ticket_type_id":ticket["ticket_type_id"],"quantity":1},{**bearer(token),"Idempotency-Key":str(uuid4())})
    order_id=UUID(order["order_id"])
    wait_for(lambda:call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CONFIRMED","order confirmation")
    def dashboard(): return call(8005,f"/events/{event_id}",headers=bearer(org))
    def sale_ready():
        value=dashboard()
        return (value["capacity"]==2 and value["remaining_capacity"]==1 and value["tickets_sold"]==1
                and value["revenue_by_currency"]==[{"currency":"MAD","amount_minor":500}]
                and value["ticket_status_counts"]=={"issued":1,"checked_in":0,"cancelled":0})
    wait_for(sale_ready,"dashboard sale projection")
    issued = call(8003,f"/orders/{order_id}/tickets",headers=bearer(token))
    assert len(issued) == 1
    call(8003,"/check-in",{"code":issued[0]["code"]},bearer(org))
    wait_for(lambda: dashboard()["ticket_status_counts"]=={"issued":0,"checked_in":1,"cancelled":0}, "ticket check-in projection")
    call(8001,f"/events/{event_id}/transitions/cancel",{},bearer(org))
    wait_for(lambda:call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CANCELLED","order cancellation")
    def refund_ready():
        value=dashboard()
        return (value["capacity"]==2 and value["remaining_capacity"]==2 and value["tickets_sold"]==0
                and value["revenue_by_currency"]==[] and value["ticket_status_counts"]=={"issued":0,"checked_in":0,"cancelled":1})
    wait_for(refund_ready,"dashboard refund projection")
    before=dashboard()
    def side_effect_counts():
        with psycopg.connect(pdb) as c:
            charges=c.execute("SELECT count(*) FROM charges WHERE order_id=%s",(order_id,)).fetchone()[0]
            refunds=c.execute("SELECT count(*) FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(order_id,)).fetchone()[0]
        with psycopg.connect(tdb) as c:
            ticket_events=c.execute("SELECT count(*) FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(order_id,)).fetchone()[0]
        return charges,refunds,ticket_events
    effects_before=side_effect_counts()
    assert call(8005,"/rebuild",{},bearer(admin))["events_replayed"]>0
    assert dashboard()==before
    assert side_effect_counts()==effects_before
    print("PASS: order and ticket projections, check-in, event refund and replay produce the same dashboard")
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
