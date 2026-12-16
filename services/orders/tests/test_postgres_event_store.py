import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest

from app.adapters.postgres_event_store import PostgresOrderEventStore
from app.application.event_store import ConcurrencyError
from app.domain.order import Order, OrderEvent, OrderStatus

DATABASE_URL = os.getenv(
    "ORDERS_TEST_DATABASE_URL",
    "postgresql://eventhub:eventhub_local@127.0.0.1:5432/eventhub_orders_test",
)


@pytest.fixture
def order_id():
    value = uuid4()
    yield value
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute("DELETE FROM order_events WHERE order_id = %s", (value,))


def make_event(order_id):
    return Order.create(order_id, uuid4(), uuid4(), uuid4(), 2)


def test_saves_and_replays_order_events(order_id):
    store = PostgresOrderEventStore(DATABASE_URL)
    store.append(order_id, 0, [make_event(order_id)])
    store.append(order_id, 1, [OrderEvent("OrderConfirmed", 1, {})])
    events = store.load(order_id)
    order = Order.replay(events)
    assert len(events) == 2
    assert order.order_id == order_id
    assert order.quantity == 2
    assert order.status == OrderStatus.CONFIRMED


def test_rejects_a_stale_expected_version(order_id):
    store = PostgresOrderEventStore(DATABASE_URL)
    event = make_event(order_id)
    store.append(order_id, 0, [event])
    with pytest.raises(ConcurrencyError):
        store.append(order_id, 0, [event])
    assert len(store.load(order_id)) == 1


def test_concurrent_writers_cannot_both_append_at_same_version(order_id):
    store = PostgresOrderEventStore(DATABASE_URL)
    event = make_event(order_id)
    barrier = Barrier(2)

    def append():
        barrier.wait(timeout=5)
        try:
            store.append(order_id, 0, [event])
            return "saved"
        except ConcurrencyError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: append(), range(2)))
    assert sorted(results) == ["conflict", "saved"]
    assert len(store.load(order_id)) == 1
