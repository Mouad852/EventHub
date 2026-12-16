"""Exercise real HTTP verification after a provider response times out."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from app.adapters.payment_verifier import HttpPaymentVerifier
from app.adapters.postgres_availability import PostgresAvailability
from app.main import app, get_payment_verifier, get_repository
from app.security import require_internal

AVAIL_DB = os.getenv("AVAILABILITY_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5433/eventhub_availability_test")
PAY_DB = os.getenv("PAYMENTS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5434/eventhub_payments_test")


def test_timeout_lookup_and_verified_commit(monkeypatch):
    monkeypatch.setenv("EVENTHUB_INTERNAL_KEY", "test-internal-key")
    payments_dir = Path(__file__).resolve().parents[2] / "payments"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "PAYMENTS_DATABASE_URL": PAY_DB}
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], cwd=payments_dir, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ticket, order, event_id, key = uuid4(), uuid4(), uuid4(), str(uuid4())
    repo = PostgresAvailability(AVAIL_DB)
    try:
        for _ in range(100):
            try:
                with urlopen(base + "/health/live", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except (OSError, URLError):
                if process.poll() is not None:
                    pytest.fail("Payment simulator failed to start")
                time.sleep(0.1)
        else:
            pytest.fail("Payment simulator did not become ready")
        with psycopg.connect(AVAIL_DB) as conn:
            conn.execute("INSERT INTO events(event_id,organizer_id,title,venue,city,category,starts_at,status) VALUES (%s,%s,'Test','Room','City','Workshop',clock_timestamp()+interval '1 day','PUBLISHED')", (event_id, uuid4()))
        repo.add_inventory(ticket, event_id, 1, 250, "MAD")
        hold = repo.create_hold(order, ticket, 1)
        repo.begin_payment(hold.hold_id)
        data = json.dumps({"order_id": str(order), "amount_minor": 250, "currency": "MAD", "simulation": "timeout_after_charge"}).encode()
        request = Request(base + "/charges", data=data, method="POST", headers={"Content-Type": "application/json", "Idempotency-Key": key, "X-Internal-Key":"test-internal-key"})
        with pytest.raises((TimeoutError, socket.timeout, URLError)):
            urlopen(request, timeout=0.2)
        lookup = Request(base + "/charge-lookup", headers={"Idempotency-Key": key, "X-Internal-Key":"test-internal-key"})
        with urlopen(lookup, timeout=3) as response:
            charge = json.load(response)
        assert charge["status"] == "SUCCEEDED"
        app.dependency_overrides[get_repository] = lambda: repo
        app.dependency_overrides[require_internal] = lambda: None
        app.dependency_overrides[get_payment_verifier] = lambda: HttpPaymentVerifier(base)
        with TestClient(app) as client:
            result = client.post(f"/holds/{hold.hold_id}/commit", json={"charge_id": charge["charge_id"]})
            assert result.status_code == 200, result.text
            assert result.json()["status"] == "SOLD"
    finally:
        app.dependency_overrides.clear()
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        with psycopg.connect(AVAIL_DB) as conn:
            conn.execute("DELETE FROM ticket_holds WHERE ticket_type_id=%s", (ticket,))
            conn.execute("DELETE FROM ticket_inventory WHERE ticket_type_id=%s", (ticket,))
            conn.execute("DELETE FROM events WHERE event_id=%s", (event_id,))
        with psycopg.connect(PAY_DB) as conn:
            conn.execute("DELETE FROM charges WHERE idempotency_key=%s", (key,))
