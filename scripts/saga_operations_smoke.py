"""Exercise admin saga review against an isolated order-service container and test DB."""
import json
import shutil
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
import psycopg
from smoke_auth import INTERNAL_KEY, admin_token, bearer, clean_users, create_user

ROOT = Path(__file__).resolve().parents[1]
docker = shutil.which("docker") or r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
db = "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test"
container_id, users, order_id = None, [], uuid4()

def command(*args):
    return subprocess.run([docker,*args],cwd=ROOT,text=True,capture_output=True,check=True,timeout=40).stdout.strip()

def request(url, headers=None, body=None):
    req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                  headers={"Content-Type":"application/json",**(headers or {})}, method="POST" if body is not None else "GET")
    with urlopen(req, timeout=5) as response:
        content = response.read().decode()
        return json.loads(content) if "application/json" in response.headers.get("Content-Type", "") else content

try:
    container_id = command("compose","run","--no-deps","-d","--name","eventhub-saga-review-"+uuid4().hex,
                           "-e","ORDERS_DATABASE_URL=postgresql://eventhub:eventhub_local@orders-db:5432/eventhub_orders_test",
                           "-p","127.0.0.1::8000","orders")
    port = command("port",container_id,"8000/tcp").rsplit(":",1)[1]
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic()+30
    while True:
        try:
            if request(base+"/health/live")["status"] == "alive": break
        except (URLError, TimeoutError, OSError):
            pass
        if time.monotonic() >= deadline: raise TimeoutError("Isolated order service did not start")
        time.sleep(.2)
    with psycopg.connect(db) as conn:
        conn.execute("INSERT INTO booking_sagas(order_id,stage,attempts,last_error,next_attempt_at) VALUES (%s,'REFUND',5,'payment request failed (unavailable)',clock_timestamp()+interval '1 hour')", (order_id,))
    attendee, attendee_token = create_user("attendee"); users.append(attendee)
    try:
        request(base+"/admin/sagas",bearer(attendee_token))
        raise AssertionError("Non-admin accessed saga review")
    except HTTPError as exc:
        assert exc.code == 403
    admin = admin_token()
    entries = request(base+"/admin/sagas?min_attempts=5",bearer(admin))
    entry = next(item for item in entries if item["order_id"] == str(order_id))
    assert entry["stage"] == "REFUND" and entry["attempts"] == 5 and "context" not in entry
    assert "eventhub_sagas_needing_review " in request(base+"/internal/metrics", {"X-Internal-Key":INTERNAL_KEY})
    assert request(base+f"/admin/sagas/{order_id}/retry",bearer(admin),{})["status"] == "retry_scheduled"
    history = request(base+f"/admin/sagas/{order_id}/retry-history",bearer(admin))
    assert len(history) == 1 and history[0]["stage"] == "REFUND"
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT stage,attempts,next_attempt_at <= clock_timestamp() FROM booking_sagas WHERE order_id=%s", (order_id,)).fetchone() == ("REFUND",5,True)
    print("PASS: isolated admin review, access control, safe retry scheduling and audit")
finally:
    if container_id:
        subprocess.run([docker,"rm","-f",container_id],cwd=ROOT,capture_output=True,timeout=40,check=False)
    with psycopg.connect(db) as conn:
        conn.execute("DELETE FROM saga_retry_audit WHERE order_id=%s", (order_id,))
        conn.execute("DELETE FROM booking_sagas WHERE order_id=%s", (order_id,))
    clean_users(users)
