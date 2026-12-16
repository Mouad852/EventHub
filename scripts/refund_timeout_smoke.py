"""Check provider refund recovery after a response timeout with disposable records."""
import json
import socket
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4
import psycopg
from smoke_auth import INTERNAL_KEY

base = "http://127.0.0.1:8002"
charge_key, refund_key = str(uuid4()), str(uuid4())
db = "postgresql://eventhub:eventhub_local@127.0.0.1:5434/eventhub_payments"

def send(path, body, key, timeout=5):
    request = Request(base+path, data=json.dumps(body).encode(), method="POST", headers={"Content-Type":"application/json", "Idempotency-Key":key, "X-Internal-Key":INTERNAL_KEY})
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)

try:
    charge = send("/charges", {"order_id":str(uuid4()),"amount_minor":250,"currency":"MAD"}, charge_key)
    try:
        send("/refunds", {"charge_id":charge["charge_id"],"simulation":"timeout_after_refund"}, refund_key, timeout=0.3)
        raise AssertionError("Expected provider response to time out")
    except (TimeoutError, socket.timeout, URLError):
        pass
    request = Request(base+"/refund-lookup", headers={"Idempotency-Key":refund_key, "X-Internal-Key":INTERNAL_KEY})
    with urlopen(request, timeout=5) as response:
        refund = json.load(response)
    assert refund["status"] == "SUCCEEDED" and refund["charge_id"] == charge["charge_id"]
    assert send("/refunds", {"charge_id":charge["charge_id"]}, refund_key) == refund
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM refunds WHERE idempotency_key=%s",(refund_key,)).fetchone()[0] == 1
    print("PASS: timeout, lookup, idempotent refund")
finally:
    with psycopg.connect(db) as conn:
        conn.execute("DELETE FROM refunds WHERE idempotency_key=%s",(refund_key,))
        conn.execute("DELETE FROM charges WHERE idempotency_key=%s",(charge_key,))
