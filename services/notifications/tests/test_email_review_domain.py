"""Review decisions without database, provider, or web framework."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.domain.email_review import (
    DeliveryConflict, validate_review_request, validate_review_state,
    validate_suppression_clear, validate_suppression_version,
)


def test_review_actions_require_evidence_and_map_to_status():
    assert validate_review_request("retry", "verified", True, None) == "PENDING"
    assert validate_review_request("accepted", "verified", False, "provider-id") == "ACCEPTED"
    assert validate_review_request("cancel", "verified", False, None) == "CANCELLED"
    for action, reason, confirmed, provider_id in (
        ("unknown", "reason", True, None),
        ("cancel", "  ", False, None),
        ("retry", "reason", False, None),
        ("accepted", "reason", False, None),
        ("cancel", "reason", False, "provider-id"),
        ("retry", "reason", True, "provider-id"),
    ):
        with pytest.raises(ValueError):
            validate_review_request(action, reason, confirmed, provider_id)


def test_review_state_requires_current_version_and_stale_sending():
    now = datetime.now(timezone.utc)
    validate_review_state("REVIEW", now, now, False)
    validate_review_state("SENDING", now, now, True)
    with pytest.raises(DeliveryConflict, match="changed"):
        validate_review_state("REVIEW", now, now - timedelta(seconds=1), False)
    for status, stale in (("SENDING", False), ("ACCEPTED", True), ("PENDING", True)):
        with pytest.raises(DeliveryConflict, match="Only review"):
            validate_review_state(status, now, now, stale)


def test_suppression_clear_requires_confirmation_reason_and_current_version():
    validate_suppression_clear("Address verified", True)
    for reason, confirmed in (("", True), ("   ", True), ("verified", False)):
        with pytest.raises(ValueError):
            validate_suppression_clear(reason, confirmed)
    version = uuid4()
    validate_suppression_version(version, version)
    with pytest.raises(DeliveryConflict, match="changed"):
        validate_suppression_version(version, uuid4())
