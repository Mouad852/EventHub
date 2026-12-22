"""Classify known booking failures independently of transport and storage."""
from dataclasses import dataclass


@dataclass(frozen=True)
class FailureDecision:
    stage: str
    event: str
    reason: str
    compensation_reason: str | None = None


def classify_failure(stage: str, service: str, status: int | None, organizer_cancel: bool) -> FailureDecision | None:
    """Return a terminal/compensating transition, or None when retry is required."""
    if service == "availability" and ((stage == "HOLD" and status in (404, 409)) or (stage == "BEGIN" and status == 409)):
        return FailureDecision("CANCELLED", "OrderCancelled", "reservation_unavailable")
    if stage == "CANCEL_TICKETS" and service == "tickets" and status == 409 and not organizer_cancel:
        return FailureDecision("COMPLETED", "CancellationRejected", "ticket_already_used")
    if stage == "ISSUE" and service == "tickets" and status == 409:
        return FailureDecision("COMPENSATE_TICKETS", "BookingCompensationStarted", "ticket_issuance_failed", "ticket_issuance_failed")
    if stage == "COMMIT" and service == "availability" and status == 409:
        return FailureDecision("COMPENSATE_PREPARE", "BookingCompensationStarted", "allocation_commit_failed", "allocation_commit_failed")
    return None
