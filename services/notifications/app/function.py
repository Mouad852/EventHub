"""One invocation handles one event; local worker runs each invocation in a new process."""
import json
import sys

from opentelemetry import trace

from app.adapters.http_client import request
from app.adapters.event_services import HttpEventServices
from app.application.event_handler import Missing, Retry, handle_event
from app.tracing import configure, parent_context


def handler(event, context=None):
    return handle_event(event, HttpEventServices(request))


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
