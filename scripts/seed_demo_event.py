"""Create or resume one clearly marked local demo event via the service APIs.

The organizer must already exist. No password, token, or personal identifier is
written to disk or printed. This helper is intended for one operator at a time.
"""
from datetime import datetime, timedelta, timezone
from getpass import getpass
from urllib.parse import urlencode

from smoke_auth import admin_token, bearer, call

MARKER = "EventHub sample data - cloud application demonstration"
TITLE = "Cloud Application Workshop (Demo)"


def find_demo(token):
    offset = 0
    while True:
        query = urlencode({"limit": 100, "offset": offset})
        page = call(8001, f"/my/events?{query}", headers=bearer(token))
        matches = [event for event in page if event["title"] == TITLE and event["description"] == MARKER]
        if matches:
            return matches[0]
        if len(page) < 100:
            return None
        offset += len(page)


def seed(organizer_token, admin_token_value):
    organizer_headers = bearer(organizer_token)
    admin_headers = bearer(admin_token_value)
    event = find_demo(organizer_token)
    if event is None:
        event = call(8001, "/events", {
            "title": TITLE,
            "description": MARKER,
            "venue": "Demo Hall",
            "city": "Rabat",
            "category": "Workshop",
            "starts_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        }, organizer_headers)
    event_id = event["event_id"]
    if event["status"] in {"REMOVED", "CANCELLED", "SUSPENDED"}:
        raise RuntimeError("The existing demo event needs manual review before it can be reused")
    starts_at = datetime.fromisoformat(event["starts_at"].replace("Z", "+00:00"))
    if starts_at.tzinfo is None or starts_at <= datetime.now(timezone.utc):
        raise RuntimeError("The existing demo event date needs to be updated before reuse")
    ticket_types = call(8001, f"/events/{event_id}/ticket-types", headers=organizer_headers)
    if not ticket_types:
        call(8001, f"/events/{event_id}/ticket-types", {
            "name": "General admission", "capacity": 30,
            "price_minor": 5000, "currency": "MAD",
        }, organizer_headers)
    if event["status"] == "DRAFT":
        event = call(8001, f"/events/{event_id}/transitions/submit", {}, organizer_headers)
    if event["status"] == "PENDING":
        event = call(8001, f"/events/{event_id}/transitions/approve", {}, admin_headers)
    if event["status"] != "PUBLISHED":
        raise RuntimeError("Demo event was not published")
    return event


def main():
    email = input("Existing organizer email: ").strip()
    password = getpass("Organizer password: ")
    token = call(8004, "/login", {"email": email, "password": password})["access_token"]
    profile = call(8004, "/me", headers=bearer(token))
    if profile["role"] != "organizer":
        raise RuntimeError("The selected account must have the organizer role")
    seed(token, admin_token())
    print("Demo event is published. Search for 'Cloud Application Workshop (Demo)' in the application.")
    print("Run this command again to resume an existing matching demo event.")


if __name__ == "__main__":
    main()
