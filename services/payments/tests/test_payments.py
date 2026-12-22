import os
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import psycopg
import pytest
from app.domain import PaymentConflict
from app.repository import PostgresPayments

DB = os.getenv("PAYMENTS_TEST_DATABASE_URL", "postgresql://eventhub:eventhub_local@127.0.0.1:5434/eventhub_payments_test")

@pytest.fixture
def key():
    value = str(uuid4())
    yield value
    with psycopg.connect(DB) as conn:
        conn.execute("DELETE FROM refunds WHERE charge_id IN (SELECT charge_id FROM charges WHERE idempotency_key=%s)", (value,))
        conn.execute("DELETE FROM charges WHERE idempotency_key=%s", (value,))


def test_charge_is_durable_idempotent_and_reconcilable(key):
    repo = PostgresPayments(DB)
    order = uuid4()
    charge = repo.charge(order, 250, "MAD", key, "SUCCEEDED")
    assert repo.by_key(key) == charge
    assert repo.get(charge.charge_id) == charge
    assert repo.charge(order, 250, "MAD", key, "DECLINED") == charge
    with pytest.raises(PaymentConflict):
        repo.charge(order, 251, "MAD", key, "SUCCEEDED")


def test_simultaneous_charges_create_one_outcome(key):
    repo = PostgresPayments(DB)
    order = uuid4()
    barrier = Barrier(2)
    def charge(_):
        barrier.wait(timeout=5)
        return repo.charge(order, 250, "MAD", key, "SUCCEEDED")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(charge, range(2)))
    assert results[0] == results[1]


def test_refund_idempotency_and_no_double_refund(key):
    repo = PostgresPayments(DB)
    charge = repo.charge(uuid4(), 250, "MAD", key, "SUCCEEDED")
    refund_key = str(uuid4())
    refund = repo.refund(charge.charge_id, refund_key)
    assert repo.refund(charge.charge_id, refund_key) == refund
    assert repo.refund_by_key(refund_key) == refund
    assert repo.get(charge.charge_id).status == "REFUNDED"
    assert repo.by_key(key).status == "REFUNDED"
    assert repo.charge(charge.order_id, 250, "MAD", key, "SUCCEEDED").status == "REFUNDED"
    with pytest.raises(PaymentConflict):
        repo.refund(charge.charge_id, str(uuid4()))


def test_declined_charge_cannot_be_refunded(key):
    repo = PostgresPayments(DB)
    charge = repo.charge(uuid4(), 250, "MAD", key, "DECLINED")
    with pytest.raises(PaymentConflict):
        repo.refund(charge.charge_id, str(uuid4()))


def test_simultaneous_refunds_with_different_keys_create_only_one(key):
    repo = PostgresPayments(DB)
    charge = repo.charge(uuid4(), 250, "MAD", key, "SUCCEEDED")
    barrier = Barrier(2)
    def refund(_):
        barrier.wait(timeout=5)
        try:
            return repo.refund(charge.charge_id, str(uuid4())).status
        except PaymentConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(refund, range(2))) == ["SUCCEEDED", "conflict"]
    with psycopg.connect(DB) as conn:
        assert conn.execute("SELECT count(*) FROM refunds WHERE charge_id=%s", (charge.charge_id,)).fetchone()[0] == 1
