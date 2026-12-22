"""Read event ownership and projection events from the owning services."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

from app.application.dashboard import SourceNotFound, SourceUnavailable


class HttpProjectionSources:
    def __init__(self, orders: str | None, availability: str | None, tickets: str | None, key: str | None):
        self.orders = orders.rstrip("/") if orders else None
        self.availability = availability.rstrip("/") if availability else None
        self.tickets = tickets.rstrip("/") if tickets else None
        self.key = key

    def _get(self, url: str):
        if not self.key:
            raise SourceUnavailable("Internal authentication is not configured")
        try:
            with urlopen(Request(url, headers={"X-Internal-Key": self.key}), timeout=10) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 404:
                raise SourceNotFound("Event not found") from exc
            raise SourceUnavailable("Source service unavailable") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise SourceUnavailable("Source service unavailable") from exc

    def get_organizer(self, event_id: UUID) -> UUID:
        if not self.orders or not self.availability:
            raise SourceUnavailable("Projection sources are not configured")
        event = self._get(f"{self.availability}/internal/events/{event_id}")
        try:
            return UUID(event["organizer_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceUnavailable("Event ownership is unavailable") from exc

    def fetch_events(self) -> list[dict]:
        if not self.orders or not self.availability:
            raise SourceUnavailable("Projection sources are not configured")
        if not self.tickets:
            raise SourceUnavailable("Ticket projection source is not configured")
        streams = [self._get(f"{base}/internal/projection/events")
                   for base in (self.orders, self.availability, self.tickets)]
        if not all(isinstance(events, list) for events in streams):
            raise SourceUnavailable("Projection source response is invalid")
        return [event for events in streams for event in events]
