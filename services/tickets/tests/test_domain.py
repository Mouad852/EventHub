"""Ticket decisions and event replay require no infrastructure."""
from uuid import uuid4

import pytest

from app.domain import (
    Conflict, NotFound, Ticket, decide_cancellation, decide_check_in,
    decide_issuance, replay, validate_issuance_block,
)


def ticket(status="ISSUED"):
    return Ticket(uuid4(), uuid4(), uuid4(), "test-code", status)


def test_check_in_decision_replays_to_checked_in():
    issued = ticket()
    event = decide_check_in(issued)
    rebuilt = replay([
        ("TicketIssued", 1, {"ticket_id": str(issued.ticket_id), "order_id": str(issued.order_id),
                             "hold_id": str(issued.hold_id), "code": issued.code}),
        (event.event_type, 1, event.data),
    ])
    assert event.ticket_id == issued.ticket_id
    assert rebuilt.status == "CHECKED_IN"


@pytest.mark.parametrize("status", ["CHECKED_IN", "CANCELLED"])
def test_used_or_cancelled_ticket_cannot_check_in(status):
    with pytest.raises(Conflict, match="not available"):
        decide_check_in(ticket(status))


def test_attendee_cancellation_rejects_entire_partly_used_order():
    with pytest.raises(Conflict, match="already-used"):
        decide_cancellation([ticket(), ticket("CHECKED_IN")], "attendee_cancellation")


def test_forced_event_cancellation_includes_used_tickets_but_skips_cancelled():
    unused, used, cancelled = ticket(), ticket("CHECKED_IN"), ticket("CANCELLED")
    changes = decide_cancellation([unused, used, cancelled], "event_cancelled")
    assert {change.ticket_id for change in changes} == {unused.ticket_id, used.ticket_id}
    assert all(change.event_type == "TicketCancelled" and change.data == {"reason": "event_cancelled"} for change in changes)
    assert decide_cancellation([cancelled], "event_cancelled") == []


def test_compensation_fences_empty_orders_and_refuses_used_tickets():
    assert decide_cancellation([], "issuance_compensation") == []
    with pytest.raises(Conflict, match="manual review"):
        decide_cancellation([ticket(), ticket("CHECKED_IN")], "issuance_compensation")
    with pytest.raises(NotFound):
        decide_cancellation([], "attendee_cancellation")
    with pytest.raises(ValueError):
        decide_cancellation([], "unknown")


def test_issuance_idempotency_and_fence_rules():
    hold, charge = uuid4(), uuid4()
    assert decide_issuance(hold, charge, 2, False, None)
    assert not decide_issuance(hold, charge, 2, False, (hold, charge, 2))
    with pytest.raises(Conflict, match="different"):
        decide_issuance(hold, charge, 3, False, (hold, charge, 2))
    with pytest.raises(Conflict, match="blocked"):
        decide_issuance(hold, charge, 2, True, (hold, charge, 2))
    with pytest.raises(ValueError, match="positive"):
        decide_issuance(hold, charge, 0, False, None)


def test_issuance_block_requires_matching_reservation_and_charge():
    hold, charge = uuid4(), uuid4()
    validate_issuance_block(hold, charge, None, (hold, charge))
    validate_issuance_block(hold, charge, (hold, charge), None)
    with pytest.raises(Conflict, match="does not match"):
        validate_issuance_block(hold, charge, (hold, charge), (hold, uuid4()))
