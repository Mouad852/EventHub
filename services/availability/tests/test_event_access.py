from uuid import uuid4

import pytest

from app.application.event_access import (
    EventAccessDenied,
    authorize_event_manager,
    authorize_moderation,
    authorize_organizer,
)


def test_organizer_can_manage_own_event():
    organizer_id = uuid4()
    authorize_event_manager(organizer_id, "organizer", organizer_id)


def test_other_organizers_and_attendees_cannot_manage_event():
    organizer_id = uuid4()
    with pytest.raises(EventAccessDenied, match="Event access denied"):
        authorize_event_manager(uuid4(), "organizer", organizer_id)
    with pytest.raises(EventAccessDenied, match="Event access denied"):
        authorize_event_manager(organizer_id, "attendee", organizer_id)


def test_administrator_can_manage_another_organizers_event():
    authorize_event_manager(uuid4(), "administrator", uuid4())


def test_only_administrator_can_moderate():
    authorize_moderation("administrator")
    for role in ("organizer", "attendee"):
        with pytest.raises(EventAccessDenied, match="Administrator role required"):
            authorize_moderation(role)


def test_organizer_role_is_allowed():
    authorize_organizer("organizer")


def test_non_organizer_roles_are_rejected():
    for role in ("administrator", "attendee"):
        with pytest.raises(EventAccessDenied, match="Organizer role required"):
            authorize_organizer(role)
