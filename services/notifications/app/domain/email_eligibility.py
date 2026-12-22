"""Email eligibility decisions with no service, database or provider dependencies."""
from datetime import datetime, timedelta


def decide_message(message: dict, order: dict, user: dict) -> str:
    if (str(order["attendee_id"]) != str(message["user_id"])
            or str(order["event_id"]) != str(message["event_id"])):
        return "review"
    if user.get("blocked") or user.get("email", "").casefold() != message["recipient_email"].casefold():
        return "cancel"
    status = order["status"]
    if message["kind"] == "cancellation":
        return "send" if status == "CANCELLED" else "retry"
    if status == "CANCELLING":
        return "retry"
    if status != "CONFIRMED":
        return "cancel"
    if message["kind"] == "reminder":
        return "check_reminder"
    return "send"


def decide_reminder(event: dict, now: datetime) -> str:
    if event["status"] in {"CANCELLED", "REMOVED"}:
        return "cancel"
    if event["status"] != "PUBLISHED":
        return "retry"
    start = datetime.fromisoformat(event["starts_at"].replace("Z", "+00:00"))
    if start.tzinfo is None:
        return "review"
    if start <= now:
        return "cancel"
    if start > now + timedelta(hours=24):
        return "review"
    return "send"
