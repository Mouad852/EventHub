"""Temporarily stop RabbitMQ to check outbox recovery; restores it in finally."""
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4
import psycopg
from smoke_auth import admin_token, bearer, call, clean_users, create_user

ROOT=Path(__file__).resolve().parents[1]
DOCKER=shutil.which("docker") or r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
DB=lambda port,name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/{name}"
odb,adb,pdb,tdb=DB(5432,"eventhub_orders"),DB(5433,"eventhub_availability"),DB(5434,"eventhub_payments"),DB(5435,"eventhub_tickets")
event_id=order_id=None
users=[]
broker_stopped=False

def compose(action):
    subprocess.run([DOCKER,"compose",action,"rabbitmq"],cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=40)


def wait_for(predicate, description, timeout=60):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate(): return
        time.sleep(.5)
    raise TimeoutError(description)

try:
    organizer,org=create_user("organizer"); users.append(organizer)
    attendee,token=create_user("attendee"); users.append(attendee)
    admin=admin_token()
    event=call(8001,"/events",{"title":"Outbox recovery test","description":"","venue":"Room","city":"Rabat","category":"Workshop","starts_at":(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()},bearer(org))
    event_id=UUID(event["event_id"])
    kind=call(8001,f"/events/{event_id}/ticket-types",{"name":"General","capacity":1,"price_minor":500,"currency":"MAD"},bearer(org))
    call(8001,f"/events/{event_id}/transitions/submit",{},bearer(org)); call(8001,f"/events/{event_id}/transitions/approve",{},bearer(admin))
    compose("stop"); broker_stopped=True
    created=call(8000,"/orders",{"event_id":str(event_id),"ticket_type_id":kind["ticket_type_id"],"quantity":1},{**bearer(token),"Idempotency-Key":str(uuid4())})
    order_id=UUID(created["order_id"])
    wait_for(lambda:call(8000,f"/orders/{order_id}",headers=bearer(token))["status"]=="CONFIRMED","order while broker is unavailable")
    with psycopg.connect(odb) as conn:
        assert conn.execute("SELECT count(*) FROM order_outbox WHERE order_id=%s AND published_at IS NULL",(order_id,)).fetchone()[0]>0
    compose("start"); broker_stopped=False
    def projected():
        view=call(8005,f"/events/{event_id}",headers=bearer(org))
        return view["tickets_sold"]==1 and view["remaining_capacity"]==0 and view["revenue_by_currency"]==[{"currency":"MAD","amount_minor":500}]
    wait_for(projected,"outbox delivery after broker recovery",timeout=75)
    print("PASS: booking while broker is down and dashboard recovery afterward")
finally:
    if broker_stopped:
        compose("start")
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
