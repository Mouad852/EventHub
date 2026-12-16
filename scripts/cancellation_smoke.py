"""Authenticated attendee cancellation smoke test with disposable records."""
import time
from uuid import UUID, uuid4
import psycopg
from smoke_auth import bearer, call, clean_users, create_user

DB=lambda port,name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/{name}"
odb,adb,pdb,tdb=DB(5432,"eventhub_orders"),DB(5433,"eventhub_availability"),DB(5434,"eventhub_payments"),DB(5435,"eventhub_tickets")

def wait_for(predicate,timeout=45):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate(): return
        time.sleep(.25)
    raise TimeoutError("Timed out waiting for order")


def run(used):
    kind,event,order_id=uuid4(),uuid4(),None
    users=[]
    try:
        organizer,org_token=create_user("organizer"); users.append(organizer)
        attendee,token=create_user("attendee"); users.append(attendee)
        with psycopg.connect(adb) as conn:
            conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')",(event,organizer))
            conn.execute("INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency) VALUES (%s,%s,1,250,'MAD')",(kind,event))
        created=call(8000,"/orders",{"event_id":str(event),"ticket_type_id":str(kind),"quantity":1},{**bearer(token),"Idempotency-Key":str(uuid4())})
        order_id=UUID(created["order_id"])
        wait_for(lambda:call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CONFIRMED")
        ticket=call(8003,f"/orders/{order_id}/tickets",headers=bearer(token))[0]
        if used: call(8003,"/check-in",{"code":ticket["code"]},bearer(org_token))
        call(8000,f"/orders/{order_id}/cancel",{},bearer(token))
        if used:
            def rejected():
                with psycopg.connect(odb) as conn:
                    return conn.execute("SELECT count(*) FROM order_events WHERE order_id=%s AND event_type='CancellationRejected'",(order_id,)).fetchone()[0]==1
            wait_for(rejected)
            assert call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CONFIRMED"
            with psycopg.connect(pdb) as conn:
                assert conn.execute("SELECT count(*) FROM refunds r JOIN charges c ON r.charge_id=c.charge_id WHERE c.order_id=%s",(order_id,)).fetchone()[0]==0
        else:
            wait_for(lambda:call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CANCELLED")
            assert call(8003,f"/tickets/{ticket['ticket_id']}",headers=bearer(token))["status"]=="CANCELLED"
            with psycopg.connect(pdb) as conn:
                assert conn.execute("SELECT count(*) FROM refunds r JOIN charges c ON r.charge_id=c.charge_id WHERE c.order_id=%s",(order_id,)).fetchone()[0]==1
            with psycopg.connect(adb) as conn:
                assert conn.execute("SELECT status FROM ticket_holds WHERE order_id=%s",(order_id,)).fetchone()[0]=="RELEASED"
        print("PASS:","used ticket rejection" if used else "ticket cancellation, refund and capacity release")
    finally:
        if order_id:
            with psycopg.connect(odb) as conn:
                conn.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE",(order_id,)); conn.execute("DELETE FROM booking_sagas WHERE order_id=%s",(order_id,)); conn.execute("DELETE FROM order_events WHERE order_id=%s",(order_id,)); conn.execute("DELETE FROM order_requests WHERE order_id=%s",(order_id,))
            with psycopg.connect(tdb) as conn:
                conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(order_id,)); conn.execute("DELETE FROM ticket_index WHERE order_id=%s",(order_id,)); conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s",(order_id,))
            with psycopg.connect(pdb) as conn:
                conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(order_id,)); conn.execute("DELETE FROM charges WHERE order_id=%s",(order_id,))
        with psycopg.connect(adb) as conn:
            conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s",(kind,)); conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s",(kind,)); conn.execute("DELETE FROM events WHERE event_id=%s",(event,))
        clean_users(users)

run(False)
run(True)
