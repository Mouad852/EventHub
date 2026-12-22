from uuid import UUID


class EventAccessDenied(Exception):
    pass


def authorize_event_manager(
    user_id: UUID,
    role: str,
    organizer_id: UUID,
) -> None:
    if role == "administrator":
        return

    if role != "organizer" or user_id != organizer_id:
        raise EventAccessDenied("Event access denied")


def authorize_moderation(role: str) -> None:
    if role != "administrator":
        raise EventAccessDenied("Administrator role required")


def authorize_organizer(role: str) -> None:
    if role != "organizer":
        raise EventAccessDenied("Organizer role required")
