"""Payment decisions and use cases run without a database or web framework."""
from uuid import uuid4

import pytest

from app.application import payments
from app.domain import (
    Charge, PaymentConflict, PaymentNotFound, Refund, validate_charge_retry,
    validate_refundable, validate_refund_retry,
)


def test_charge_retry_must_match_original_payment_details():
    original = Charge(uuid4(), uuid4(), 500, "MAD", "REFUNDED")
    validate_charge_retry(original, original.order_id, 500, "MAD")
    for order, amount, currency in [(uuid4(), 500, "MAD"), (original.order_id, 501, "MAD"), (original.order_id, 500, "EUR")]:
        with pytest.raises(PaymentConflict):
            validate_charge_retry(original, order, amount, currency)


def test_only_existing_successful_charge_can_be_refunded():
    order = uuid4()
    validate_refundable(Charge(uuid4(), order, 500, "MAD", "SUCCEEDED"))
    with pytest.raises(PaymentNotFound):
        validate_refundable(None)
    for status in ("DECLINED", "REFUNDED"):
        with pytest.raises(PaymentConflict):
            validate_refundable(Charge(uuid4(), order, 500, "MAD", status))


def test_refund_retry_must_match_the_original_charge():
    refund = Refund(uuid4(), uuid4(), "SUCCEEDED")
    assert validate_refund_retry(refund, refund.charge_id) == refund
    for existing, charge in [(None, refund.charge_id), (refund, uuid4())]:
        with pytest.raises(PaymentConflict):
            validate_refund_retry(existing, charge)


@pytest.mark.parametrize("simulation,outcome", [("success", "SUCCEEDED"), ("decline", "DECLINED"), ("timeout_after_charge", "SUCCEEDED")])
def test_simulation_outcome_is_selected_before_persistence(simulation, outcome):
    class Repo:
        def charge(self, order, amount, currency, key, status):
            return Charge(uuid4(), order, amount, currency, status)
    result = payments.charge(Repo(), uuid4(), 500, "MAD", "key", simulation)
    assert result.status == outcome


def test_lookup_returns_domain_not_found_for_missing_record():
    class EmptyRepo:
        def by_key(self, _): return None
        def get_refund(self, _): return None
    with pytest.raises(PaymentNotFound, match="Charge not found"):
        payments.charge_by_key(EmptyRepo(), "missing")
    with pytest.raises(PaymentNotFound, match="Refund not found"):
        payments.get_refund(EmptyRepo(), uuid4())
