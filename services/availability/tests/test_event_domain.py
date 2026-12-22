import pytest

from app.domain.events import (
    EventConflict,
    validate_ticket_capacity,
    validate_ticket_type_change,
    validate_submission,
    validate_event_edit,
)


def test_removed_and_cancelled_events_cannot_be_edited():
    for status in ("REMOVED", "CANCELLED"):
        with pytest.raises(EventConflict):
            validate_event_edit(status)

    validate_event_edit("DRAFT")
    validate_event_edit("PUBLISHED")


def test_ticket_types_cannot_change_on_removed_or_cancelled_events():
    for status in ("REMOVED", "CANCELLED"):
        with pytest.raises(EventConflict):
            validate_ticket_type_change(status, adding=True)

        with pytest.raises(EventConflict):
            validate_ticket_type_change(status, adding=False)

    validate_ticket_type_change("DRAFT", adding=True)
    validate_ticket_type_change("PUBLISHED", adding=False)


def test_capacity_cannot_be_lower_than_held_and_sold_tickets():
    validate_ticket_capacity(capacity=5, used=5)
    validate_ticket_capacity(capacity=6, used=5)

    with pytest.raises(EventConflict, match="Capacity cannot be below"):
        validate_ticket_capacity(capacity=4, used=5)


def test_submission_requires_at_least_one_ticket_type():
    validate_submission(1)

    with pytest.raises(EventConflict, match="at least one ticket type"):
        validate_submission(0)
