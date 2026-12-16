from uuid import uuid4

import pytest

from app.domain.order import Order, OrderEvent, OrderStatus


def created_event() -> OrderEvent:
    return Order.create(
        order_id=uuid4(),
        attendee_id=uuid4(),
        event_id=uuid4(),
        ticket_type_id=uuid4(),
        quantity=2,
    )


def test_replay_rebuilds_a_pending_order():
    event = created_event()
    order = Order.replay([event])
    assert order.status == OrderStatus.PENDING
    assert order.quantity == 2
    assert str(order.order_id) == event.data["order_id"]


def test_replay_rebuilds_a_confirmed_order():
    order = Order.replay([
        created_event(),
        OrderEvent(event_type="OrderConfirmed", schema_version=1, data={}),
    ])
    assert order.status == OrderStatus.CONFIRMED


def test_rejects_invalid_quantity():
    with pytest.raises(ValueError, match="greater than zero"):
        Order.create(
            order_id=uuid4(), attendee_id=uuid4(), event_id=uuid4(),
            ticket_type_id=uuid4(), quantity=0,
        )


def test_rejects_unknown_event_version():
    event = created_event()
    unsupported = OrderEvent(event_type=event.event_type, schema_version=2, data=event.data)
    with pytest.raises(ValueError, match="Unsupported event version"):
        Order.replay([unsupported])


def test_cannot_confirm_without_creating_order():
    event = OrderEvent(event_type="OrderConfirmed", schema_version=1, data={})
    with pytest.raises(ValueError):
        Order.replay([event])
