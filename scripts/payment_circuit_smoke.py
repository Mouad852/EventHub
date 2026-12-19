"""Exercise a real isolated payment-container outage without stopping the main provider."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

import psycopg
from smoke_auth import INTERNAL_KEY

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "orders"))
from app.adapters.postgres_orders import PostgresOrderRepository
from app.booking_worker import BookingWorker, HttpServices
from app.circuit_breaker import CircuitBreaker
from app.domain.order import OrderStatus

docker = shutil.which("docker") or r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
DB = lambda port, name: f"postgresql://eventhub:eventhub_local@127.0.0.1:{port}/eventhub_{name}"
orders_db, availability_db, payments_db, tickets_db = DB(5432,"orders_test"), DB(5433,"availability"), DB(5434,"payments"), DB(5435,"tickets")
os.environ["EVENTHUB_INTERNAL_KEY"] = INTERNAL_KEY
container_id = None
event_id, ticket_type, order_id = uuid4(), uuid4(), None

def docker_command(*args):
    return subprocess.run([docker, *args], cwd=ROOT, text=True, capture_output=True, check=True, timeout=40).stdout.strip()

def wait_for_provider(url):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urlopen(url + "/health/live", timeout=1):
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(.2)
    raise TimeoutError("Isolated payment provider did not start")

try:
    container_id = docker_command("compose", "run", "--no-deps", "-d", "--name", "eventhub-breaker-smoke-" + uuid4().hex,
                                  "-p", "127.0.0.1::8000", "payments")
    port = docker_command("port", container_id, "8000/tcp").rsplit(":", 1)[1]
    payment_url = f"http://127.0.0.1:{port}"
    wait_for_provider(payment_url)
    with psycopg.connect(availability_db) as conn:
        conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Circuit test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')", (event_id,uuid4()))
        conn.execute("INSERT INTO ticket_inventory(ticket_type_id,event_id,capacity,price_minor,currency) VALUES (%s,%s,1,250,'MAD')", (ticket_type,event_id))
    repo = PostgresOrderRepository(orders_db)
    order, _ = repo.create_once(uuid4(), event_id, ticket_type, 1, str(uuid4()))
    order_id = order.order_id
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=15, clock=lambda: now[0])
    services = HttpServices("http://127.0.0.1:8001", payment_url, "http://127.0.0.1:8003", timeout=1, payment_breaker=breaker)
    worker = BookingWorker(orders_db, services)
    assert worker.run_once() and worker.run_once()  # Hold, then begin payment.
    docker_command("stop", container_id)
    assert worker.run_once()  # The actual connection fails; circuit opens.
    assert breaker.state == "OPEN" and repo.get(order_id).status == OrderStatus.PENDING
    with psycopg.connect(orders_db) as conn:
        assert conn.execute("SELECT stage,attempts FROM booking_sagas WHERE order_id=%s", (order_id,)).fetchone() == ("CHARGE",1)
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order_id,))
    assert worker.run_once()  # Open circuit avoids the call and preserves the saga.
    with psycopg.connect(payments_db) as conn:
        assert conn.execute("SELECT count(*) FROM charges WHERE order_id=%s", (order_id,)).fetchone()[0] == 0
    docker_command("start", container_id)
    port = docker_command("port", container_id, "8000/tcp").rsplit(":", 1)[1]
    payment_url = f"http://127.0.0.1:{port}"
    services.payment = payment_url
    wait_for_provider(payment_url)
    now[0] = 15.0
    with psycopg.connect(orders_db) as conn:
        conn.execute("UPDATE booking_sagas SET next_attempt_at=clock_timestamp() WHERE order_id=%s", (order_id,))
    for _ in range(4): assert worker.run_once()
    assert breaker.state == "CLOSED" and repo.get(order_id).status == OrderStatus.CONFIRMED
    with psycopg.connect(payments_db) as conn:
        assert conn.execute("SELECT count(*) FROM charges WHERE order_id=%s", (order_id,)).fetchone()[0] == 1
    print("PASS: isolated payment outage opened circuit; persisted booking resumed with one charge")
finally:
    if container_id:
        subprocess.run([docker, "rm", "-f", container_id], cwd=ROOT, capture_output=True, timeout=40, check=False)
    if order_id:
        with psycopg.connect(orders_db) as conn:
            conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_events WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_requests WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM order_outbox WHERE order_id=%s", (order_id,))
        with psycopg.connect(tickets_db) as conn:
            conn.execute("DELETE FROM ticket_events WHERE ticket_id IN (SELECT ticket_id FROM ticket_index WHERE order_id=%s)", (order_id,)); conn.execute("DELETE FROM ticket_index WHERE order_id=%s", (order_id,)); conn.execute("DELETE FROM ticket_issuances WHERE order_id=%s", (order_id,))
        with psycopg.connect(payments_db) as conn:
            conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE order_id=%s)", (order_id,)); conn.execute("DELETE FROM charges WHERE order_id=%s", (order_id,))
    with psycopg.connect(availability_db) as conn:
        conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket_type,)); conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket_type,)); conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))
