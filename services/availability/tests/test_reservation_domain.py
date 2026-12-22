"""Reservation rules, independent of PostgreSQL and the web framework."""
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.application import reservations
from app.domain.availability import (
    CapacityUnavailable, Conflict, Hold, validate_begin_payment_retry, validate_capacity,
    validate_event, validate_hold_retry, validate_inventory, validate_quantity,
)


def test_capacity_allows_exact_limit_and_rejects_overselling():
    validate_capacity(capacity=5, used=3, quantity=2)
    with pytest.raises(CapacityUnavailable):
        validate_capacity(capacity=5, used=4, quantity=2)
    with pytest.raises(ValueError):
        validate_capacity(capacity=5, used=0, quantity=0)


def test_only_published_matching_event_can_be_reserved():
    event_id = uuid4()
    validate_event(event_id, "PUBLISHED", event_id)
    validate_event(event_id, "PUBLISHED", None)
    for status in ("DRAFT", "PENDING", "SUSPENDED", "REMOVED", "CANCELLED"):
        with pytest.raises(Conflict, match="not published"):
            validate_event(event_id, status, event_id)
    with pytest.raises(Conflict, match="does not belong"):
        validate_event(event_id, "PUBLISHED", uuid4())


def test_inventory_requires_price_and_matching_event():
    event_id = uuid4()
    validate_inventory(event_id, event_id, 100, "MAD")
    for price, currency in ((None, "MAD"), (100, None)):
        with pytest.raises(Conflict, match="configured price"):
            validate_inventory(event_id, event_id, price, currency)
    with pytest.raises(Conflict, match="does not belong"):
        validate_inventory(event_id, uuid4(), 100, "MAD")


def test_retry_must_match_original_ticket_type_and_quantity():
    hold = Hold(uuid4(), uuid4(), uuid4(), 2, "ACTIVE", datetime.now(timezone.utc), 100, "MAD", None)
    validate_hold_retry(hold, hold.ticket_type_id, hold.quantity)
    with pytest.raises(Conflict, match="different hold"):
        validate_hold_retry(hold, uuid4(), hold.quantity)
    with pytest.raises(Conflict, match="different hold"):
        validate_hold_retry(hold, hold.ticket_type_id, hold.quantity + 1)
    validate_hold_retry(replace(hold, status="EXPIRED"), hold.ticket_type_id, hold.quantity)


def test_only_payment_in_progress_is_idempotent_after_failed_update():
    validate_begin_payment_retry("PAYMENT_IN_PROGRESS")
    for status in ("ACTIVE", "EXPIRED", "SOLD", "RELEASED"):
        with pytest.raises(Conflict):
            validate_begin_payment_retry(status)


def test_invalid_quantity_is_rejected_before_repository_access():
    class Repo:
        def create_hold(self, *_): raise AssertionError("must not allocate")
    with pytest.raises(ValueError, match="positive"):
        reservations.create(Repo(), uuid4(), uuid4(), 0)
    with pytest.raises(ValueError):
        validate_quantity(-1)
