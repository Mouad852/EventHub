"""Payment and compensation rules without database or network access."""
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.availability import (
    Conflict, Hold, HoldState, VerifiedPayment, VerifiedRefund,
    should_release_refunded, validate_commit, validate_compensation, validate_declined_release,
)


@pytest.fixture
def payment_state():
    hold = Hold(uuid4(), uuid4(), uuid4(), 2, "PAYMENT_IN_PROGRESS",
                datetime.now(timezone.utc), 150, "MAD", None)
    payment = VerifiedPayment(uuid4(), hold.order_id, 300, "MAD", "SUCCEEDED")
    return HoldState(hold, False, None), payment


def test_commit_requires_matching_successful_payment_and_no_compensation_fence(payment_state):
    state, payment = payment_state
    validate_commit(state, payment)
    for incorrect in [None, replace(payment, status="DECLINED"), replace(payment, order_id=uuid4()),
                      replace(payment, amount_minor=299), replace(payment, currency="EUR")]:
        with pytest.raises(Conflict):
            validate_commit(state, incorrect)
    with pytest.raises(Conflict, match="fenced"):
        validate_commit(replace(state, compensation_pending=True), payment)
    sold = replace(state, hold=replace(state.hold, status="SOLD", payment_charge_id=payment.charge_id))
    validate_commit(sold, payment)
    with pytest.raises(Conflict, match="different charge"):
        validate_commit(sold, replace(payment, charge_id=uuid4()))


def test_declined_release_requires_unfenced_hold_and_matching_decline(payment_state):
    state, payment = payment_state
    declined = replace(payment, status="DECLINED")
    validate_declined_release(state, declined)
    for incorrect in (payment, replace(declined, amount_minor=1), replace(declined, order_id=uuid4())):
        with pytest.raises(Conflict):
            validate_declined_release(state, incorrect)
    with pytest.raises(Conflict):
        validate_declined_release(replace(state, compensation_pending=True), declined)
    with pytest.raises(Conflict):
        validate_declined_release(replace(state, hold=replace(state.hold, payment_charge_id=uuid4())), declined)


def test_compensation_requires_valid_payment_and_compatible_hold(payment_state):
    state, payment = payment_state
    validate_compensation(state, payment)
    sold = replace(state, hold=replace(state.hold, status="SOLD", payment_charge_id=payment.charge_id))
    validate_compensation(sold, payment)
    for bad_state in (replace(state, hold=replace(state.hold, status="ACTIVE")),
                      replace(state, hold=replace(state.hold, payment_charge_id=uuid4())),
                      replace(sold, hold=replace(sold.hold, payment_charge_id=None))):
        with pytest.raises(Conflict):
            validate_compensation(bad_state, payment)
    with pytest.raises(Conflict):
        validate_compensation(state, replace(payment, currency="EUR"))


def test_refund_release_requires_fence_or_sold_and_matching_refund(payment_state):
    state, payment = payment_state
    state = replace(state, hold=replace(state.hold, payment_charge_id=payment.charge_id))
    refund = VerifiedRefund(uuid4(), payment.charge_id, "SUCCEEDED")
    with pytest.raises(Conflict):
        should_release_refunded(state, refund)
    fenced = replace(state, compensation_pending=True)
    assert should_release_refunded(fenced, refund)
    sold = replace(state, hold=replace(state.hold, status="SOLD"))
    assert should_release_refunded(sold, refund)
    for incorrect in (replace(refund, status="PENDING"), replace(refund, charge_id=uuid4())):
        with pytest.raises(Conflict):
            should_release_refunded(fenced, incorrect)
    released = replace(fenced, hold=replace(fenced.hold, status="RELEASED"), refund_id=refund.refund_id)
    assert not should_release_refunded(released, refund)
    with pytest.raises(Conflict):
        should_release_refunded(released, replace(refund, refund_id=uuid4()))
