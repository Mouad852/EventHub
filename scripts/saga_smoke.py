"""Run an authenticated booking saga smoke test using disposable records."""
import time
from urllib.request import Request, urlopen
from uuid import UUID, uuid4
import psycopg
from smoke_auth import bearer, call, clean_users, create_user

DB=lambda port,name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/{name}"
odb,adb,pdb,tdb=DB(5432,"eventhub_orders"),DB(5433,"eventhub_availability"),DB(5434,"eventhub_payments"),DB(5435,"eventhub_tickets")
ticket_type,event_id,order_id=uuid4(),uuid4(),None
users=[]
try:
    organizer, organizer_token = create_user("organizer"); users.append(organizer)
    attendee, attendee_token = create_user("attendee"); users.append(attendee)
    with psycopg.connect(adb) as conn:
        conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')",(event_id,organizer))
        conn.execute("INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency) VALUES (%s,%s,1,250,'MAD')",(ticket_type,event_id))
    order=call(8000,"/orders",{"event_id":str(event_id),"ticket_type_id":str(ticket_type),"quantity":1},{**bearer(attendee_token),"Idempotency-Key":str(uuid4())})
    order_id=UUID(order["order_id"])
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        state=call(8000,f"/orders/{order_id}",headers=bearer(attendee_token))["status"]
        if state=="CONFIRMED": break
        if state=="CANCELLED": raise AssertionError("Booking unexpectedly cancelled")
        time.sleep(.25)
    else: raise TimeoutError("Booking did not complete")
    tickets=call(8003,f"/orders/{order_id}/tickets",headers=bearer(attendee_token))
    assert len(tickets)==1 and tickets[0]["status"]=="ISSUED"
    assert call(8003,"/check-in",{"code":tickets[0]["code"]},bearer(organizer_token))["status"]=="CHECKED_IN"
    print("PASS: authenticated order -> saga -> payment -> ticket -> organizer check-in")
finally:
    if order_id:
        with psycopg.connect(odb) as c:
            c.execute("SELECT order_id FROM booking_sagas WHERE order_id=%s FOR UPDATE",(order_id,)); c.execute("DELETE FROM booking_sagas WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_events WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM order_requests WHERE order_id=%s",(order_id,))
        with psycopg.connect(tdb) as c:
            c.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM ticket_index WHERE order_id=%s",(order_id,)); c.execute("DELETE FROM ticket_issuances WHERE order_id=%s",(order_id,))
        with psycopg.connect(pdb) as c:
            c.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)",(order_id,)); c.execute("DELETE FROM charges WHERE order_id=%s",(order_id,))
    with psycopg.connect(adb) as c:
        c.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s",(ticket_type,)); c.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s",(ticket_type,)); c.execute("DELETE FROM events WHERE event_id=%s",(event_id,))
    clean_users(users)
