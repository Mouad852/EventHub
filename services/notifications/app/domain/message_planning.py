"""Pure decisions for event-triggered messages and reminder scheduling."""
from datetime import datetime, timedelta


CANCELLATION_REASONS = frozenset({
    "attendee_cancellation", "event_cancelled", "ticket_issuance_failed", "allocation_commit_failed",
})


def classify_event(event_type: str, payload: dict) -> str:
    if event_type == "OrderRedacted":
        return "redact"
    if event_type not in {"OrderConfirmed", "OrderCancelled", "ReminderDue"}:
        return "ignore"
    if event_type == "OrderCancelled" and payload.get("reason") not in CANCELLATION_REASONS:
        return "ignore"
    return "process"


def assess_order(event_type: str, status: str) -> str:
    if event_type == "OrderCancelled":
        return "continue"
    if status == "CANCELLING":
        return "retry"
    return "continue" if status == "CONFIRMED" else "ignore"


def assess_reminder(event_status: str, starts: datetime, now: datetime) -> str:
    if starts <= now or event_status in {"CANCELLED", "REMOVED"}:
        return "ignore"
    if event_status != "PUBLISHED":
        return "retry"
    if starts > now + timedelta(hours=24):
        return "defer"
    return "send"


def message_data(event_type: str, order_id: str, order: dict, event: dict, user: dict, starts: datetime) -> dict:
    kind = {"OrderConfirmed": "confirmation", "OrderCancelled": "cancellation", "ReminderDue": "reminder"}[event_type]
    title = event["title"]
    return {"message_key": f"{kind}:{order_id}", "order_id": order_id,
            "user_id": order["attendee_id"], "event_id": order["event_id"], "kind": kind,
            "recipient_email": user["email"], "subject": f"EventHub {kind}: {title}",
            "body": f"{title} — {starts.isoformat()}"}


def reminder_data(order_id: str, order: dict, starts: datetime) -> dict:
    return {"order_id": order_id, "user_id": order["attendee_id"], "event_id": order["event_id"],
            "due_at": (starts - timedelta(hours=24)).isoformat(), "event_starts_at": starts.isoformat()}
