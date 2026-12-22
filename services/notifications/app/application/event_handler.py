"""Notification event workflow, independent of HTTP and the function runtime."""
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID

from app.domain.message_planning import (
    assess_order, assess_reminder, classify_event, message_data, reminder_data,
)


class Retry(Exception):
    pass


class Missing(Exception):
    pass


class EventServices(Protocol):
    def redact_order(self, order_id: str) -> dict: ...
    def cancel_reminder(self, order_id: str) -> dict: ...
    def get_order(self, order_id: str) -> dict: ...
    def get_event(self, event_id: str) -> dict: ...
    def get_user(self, user_id: str) -> dict: ...
    def schedule_reminder(self, data: dict) -> dict: ...
    def send_message(self, data: dict) -> dict: ...


def handle_event(event: dict, services: EventServices) -> str:
    event_type = event["event_type"]
    order_id = str(UUID(event["entity_id"]))
    classification = classify_event(event_type, event.get("payload", {}))
    if classification == "redact":
        services.redact_order(order_id)
        return "ignored"
    if classification == "ignore":
        return "ignored"
    if event_type == "OrderCancelled":
        services.cancel_reminder(order_id)
    try:
        order = services.get_order(order_id)
        order_decision = assess_order(event_type, order["status"] if event_type != "OrderCancelled" else "")
        if order_decision == "retry":
            raise Retry()
        if order_decision == "ignore":
            return "ignored"
        event_data = services.get_event(order["event_id"])
        user = services.get_user(order["attendee_id"])
    except Missing:
        return "ignored"
    starts = datetime.fromisoformat(event_data["starts_at"].replace("Z", "+00:00"))
    if starts.tzinfo is None:
        raise ValueError("Event time must have a timezone")
    if event_type == "ReminderDue":
        decision = assess_reminder(event_data["status"], starts, datetime.now(timezone.utc))
        if decision == "ignore":
            return "ignored"
        if decision == "retry":
            raise Retry()
        if decision == "defer":
            services.schedule_reminder(reminder_data(order_id, order, starts))
            return "deferred"
    result = services.send_message(message_data(event_type, order_id, order, event_data, user, starts))
    if event_type == "OrderConfirmed" and starts > datetime.now(timezone.utc):
        services.schedule_reminder(reminder_data(order_id, order, starts))
    return "sent" if result["status"] in {"sent", "duplicate"} else "ignored"

