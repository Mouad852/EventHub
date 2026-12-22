import pytest

from app.domain.saga_failure import classify_failure


@pytest.mark.parametrize("stage,service,status,next_stage,event,reason", [
    ("HOLD", "availability", 404, "CANCELLED", "OrderCancelled", "reservation_unavailable"),
    ("HOLD", "availability", 409, "CANCELLED", "OrderCancelled", "reservation_unavailable"),
    ("BEGIN", "availability", 409, "CANCELLED", "OrderCancelled", "reservation_unavailable"),
    ("CANCEL_TICKETS", "tickets", 409, "COMPLETED", "CancellationRejected", "ticket_already_used"),
    ("ISSUE", "tickets", 409, "COMPENSATE_TICKETS", "BookingCompensationStarted", "ticket_issuance_failed"),
    ("COMMIT", "availability", 409, "COMPENSATE_PREPARE", "BookingCompensationStarted", "allocation_commit_failed"),
])
def test_known_failure_transitions(stage, service, status, next_stage, event, reason):
    decision = classify_failure(stage, service, status, False)
    assert (decision.stage, decision.event, decision.reason) == (next_stage, event, reason)
    assert decision.compensation_reason == (reason if event == "BookingCompensationStarted" else None)


@pytest.mark.parametrize("stage,service,status,organizer", [
    ("ISSUE", "tickets", None, False),
    ("ISSUE", "tickets", 500, False),
    ("COMMIT", "payment", 409, False),
    ("CANCEL_TICKETS", "tickets", 409, True),
    ("BEGIN", "availability", 404, False),
])
def test_uncertain_or_unclassified_failure_must_retry(stage, service, status, organizer):
    assert classify_failure(stage, service, status, organizer) is None
