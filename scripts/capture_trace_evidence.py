"""Save selected, non-sensitive timing data from one local synthetic Jaeger trace."""
import argparse
import json
from pathlib import Path
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "report-figures" / "booking-trace.json"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("trace_id", help="Trace ID printed by the traced notification smoke test")
    args = parser.parse_args()
    if len(args.trace_id) != 32 or any(c not in "0123456789abcdef" for c in args.trace_id):
        parser.error("trace ID must be 32 lowercase hexadecimal characters")
    with urlopen("http://127.0.0.1:16686/api/traces/" + args.trace_id, timeout=10) as response:
        traces = json.load(response).get("data", [])
    if len(traces) != 1:
        raise ValueError("Trace not found in local Jaeger")
    trace = traces[0]
    spans = sorted(trace["spans"], key=lambda item: item["startTime"])
    base = min(item["startTime"] for item in spans)

    def find(service, operation, after=0):
        return next(item for item in spans if trace["processes"][item["processID"]]["serviceName"] == service
                    and item["operationName"] == operation and item["startTime"] >= after)

    choices = [
        ("Orders", "POST /orders", find("eventhub-orders", "POST /orders")),
        ("Booking worker", "Hold", find("eventhub-booking-worker", "booking.hold")),
        ("Availability", "POST /holds", find("eventhub-availability", "POST /holds")),
        ("Booking worker", "Charge", find("eventhub-booking-worker", "booking.charge")),
        ("Payment", "POST /charges", find("eventhub-payments", "POST /charges")),
        ("Booking worker", "Issue", find("eventhub-booking-worker", "booking.issue")),
        ("Tickets", "POST /issues", find("eventhub-tickets", "POST /issues")),
        ("Booking worker", "Confirm", find("eventhub-booking-worker", "booking.confirm")),
    ]
    confirm = choices[-1][2]
    outbox = find("eventhub-orders-outbox", "outbox.publish", confirm["startTime"])
    function = find("eventhub-notification-function", "notification.handle", outbox["startTime"])
    choices.extend([("Orders outbox", "Publish", outbox), ("Notification function", "Handle event", function)])
    data = {"description": "Selected spans from one synthetic local booking trace; other spans omitted.",
            "rows": [{"service": service, "operation": operation,
                      "start_ms": round((span["startTime"] - base) / 1000, 3),
                      "duration_ms": round(span["duration"] / 1000, 3)}
                     for service, operation, span in choices]}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print("Saved selected synthetic trace timings without user identifiers:", OUTPUT)


if __name__ == "__main__": main()
