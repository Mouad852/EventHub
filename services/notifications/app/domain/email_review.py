"""Business rules for email delivery review and suppression."""


class DeliveryConflict(Exception):
    pass


def validate_review_request(
    action: str, reason: str, confirmed_not_accepted: bool,
    provider_message_id: str | None,
) -> str:
    if action not in {"retry", "accepted", "cancel"} or not reason.strip():
        raise ValueError("Invalid review decision")
    if action == "retry" and not confirmed_not_accepted:
        raise ValueError("Retry requires confirmation that the provider did not accept the email")
    if action == "accepted" and not provider_message_id:
        raise ValueError("Provider message ID is required to mark acceptance")
    if action != "accepted" and provider_message_id is not None:
        raise ValueError("Provider message ID is only valid when marking acceptance")
    return {"retry": "PENDING", "accepted": "ACCEPTED", "cancel": "CANCELLED"}[action]


def validate_review_state(status: str, updated_at, expected_updated_at, stale: bool) -> None:
    if updated_at != expected_updated_at:
        raise DeliveryConflict("The delivery has changed; refresh before resolving")
    if status not in {"REVIEW", "SENDING"} or (status == "SENDING" and not stale):
        raise DeliveryConflict("Only review items or interrupted submissions can be resolved")


def validate_suppression_clear(reason: str, confirmed_safe: bool) -> None:
    if not reason.strip() or not confirmed_safe:
        raise ValueError("A reason and confirmation that the address is safe are required")


def validate_suppression_version(current_version, expected_version) -> None:
    if current_version != expected_version:
        raise DeliveryConflict("Suppression has changed; refresh before clearing")
