from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.booking import RemoteError, advance


def order():
    return SimpleNamespace(order_id=uuid4(), quantity=2)


def test_valid_charge_advances_without_database_or_http():
    current = order()
    class Services:
        def charge(self, received, context):
            assert received is current
            return {"order_id": str(current.order_id), "amount_minor": 1000,
                    "currency": "MAD", "status": "SUCCEEDED", "charge_id": "charge-1"}
    context = {"unit_price_minor": 500, "currency": "MAD"}
    assert advance(Services(), "CHARGE", current, context) == ("COMMIT", "PaymentSucceeded", {"charge_id": "charge-1"})
    assert context["charge_id"] == "charge-1"


def test_mismatched_payment_is_uncertain_and_never_confirms():
    current = order()
    class Services:
        def charge(self, received, context):
            return {"order_id": str(current.order_id), "amount_minor": 1,
                    "currency": "MAD", "status": "SUCCEEDED", "charge_id": "wrong"}
    context = {"unit_price_minor": 500, "currency": "MAD"}
    with pytest.raises(RemoteError) as error:
        advance(Services(), "CHARGE", current, context)
    assert error.value.service == "payment" and error.value.status is None
    assert "charge_id" not in context


def test_duplicate_ticket_ids_are_rejected_before_confirmation():
    current = order()
    class Services:
        def issue(self, context):
            ticket = {"ticket_id": "same", "order_id": str(current.order_id),
                      "hold_id": "hold-1", "status": "ISSUED"}
            return [ticket, dict(ticket)]
    with pytest.raises(RemoteError) as error:
        advance(Services(), "ISSUE", current, {"hold_id": "hold-1"})
    assert error.value.service == "tickets" and error.value.status is None
