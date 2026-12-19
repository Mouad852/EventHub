"""One invocation handles one event; local worker runs each invocation in a new process."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID
from opentelemetry import trace
from app.tracing import configure, parent_context

class Retry(Exception):
    pass

class Missing(Exception):
    pass

def request(service, path, data=None):
    base = os.environ[service + "_URL"].rstrip("/")
    headers = {"X-Internal-Key": os.environ["EVENTHUB_INTERNAL_KEY"]}
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        with urlopen(Request(base + path, data=json.dumps(data).encode() if data is not None else None, headers=headers), timeout=3) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            raise Missing() from exc
        raise Retry() from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise Retry() from exc

def handler(event, context=None):
    event_type = event["event_type"]
    order_id = str(UUID(event["entity_id"]))
    if event_type == "OrderRedacted":
        request("NOTIFICATIONS", f"/internal/orders/{order_id}/redact", {})
        return "ignored"
    if event_type not in {"OrderConfirmed", "OrderCancelled", "ReminderDue"}:
        return "ignored"
    if event_type == "OrderCancelled":
        if event.get("payload", {}).get("reason") not in {"attendee_cancellation", "event_cancelled", "ticket_issuance_failed", "allocation_commit_failed"}:
            return "ignored"
        request("NOTIFICATIONS", f"/internal/reminders/{order_id}/cancel", {})
    try:
        order = request("ORDERS", f"/internal/orders/{order_id}")
        if event_type != "OrderCancelled":
            if order["status"] == "CANCELLING":
                raise Retry()
            if order["status"] != "CONFIRMED":
                return "ignored"
        event_data = request("AVAILABILITY", f"/internal/events/{order['event_id']}")
        user = request("IDENTITY", f"/internal/users/{order['attendee_id']}")
    except Missing:
        return "ignored"
    starts = datetime.fromisoformat(event_data["starts_at"].replace("Z", "+00:00"))
    if starts.tzinfo is None:
        raise ValueError("Event time must have a timezone")
    if event_type == "ReminderDue":
        if starts <= datetime.now(timezone.utc) or event_data["status"] in {"CANCELLED", "REMOVED"}:
            return "ignored"
        if event_data["status"] != "PUBLISHED":
            raise Retry()
    if event_type == "ReminderDue" and starts > datetime.now(timezone.utc) + timedelta(hours=24):
        request("NOTIFICATIONS", "/internal/reminders", {"order_id":order_id,"user_id":order["attendee_id"],"event_id":order["event_id"],
            "due_at":(starts-timedelta(hours=24)).isoformat(),"event_starts_at":starts.isoformat()})
        return "deferred"
    kind = {"OrderConfirmed":"confirmation", "OrderCancelled":"cancellation", "ReminderDue":"reminder"}[event_type]
    title = event_data["title"]
    result = request("NOTIFICATIONS", "/internal/messages", {"message_key":f"{kind}:{order_id}", "order_id":order_id,
        "user_id":order["attendee_id"], "event_id":order["event_id"], "kind":kind, "recipient_email":user["email"],
        "subject":f"EventHub {kind}: {title}", "body":f"{title} — {starts.isoformat()}"})
    if event_type == "OrderConfirmed" and starts > datetime.now(timezone.utc):
        request("NOTIFICATIONS", "/internal/reminders", {"order_id":order_id,"user_id":order["attendee_id"],"event_id":order["event_id"],
            "due_at":(starts-timedelta(hours=24)).isoformat(),"event_starts_at":starts.isoformat()})
    return "sent" if result["status"] in {"sent", "duplicate"} else "ignored"

def main():
    configure("eventhub-notification-function")
    try:
        event = json.load(sys.stdin)
        with trace.get_tracer(__name__).start_as_current_span("notification.handle", context=parent_context(event.get("traceparent"))):
            result = handler(event)
        print(result)
    except Retry:
        sys.exit(75)
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        sys.exit(2)
    finally:
        provider = trace.get_tracer_provider()
        if hasattr(provider, "force_flush"):
            provider.force_flush(timeout_millis=2000)

if __name__ == "__main__":
    main()
