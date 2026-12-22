"""Fetch authorization facts from owning services, failing closed on errors."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID
from fastapi import HTTPException
from app.application.ports import AuthorizationUnavailable


class AccessChecker:
    def __init__(self, orders_url: str, availability_url: str, internal_key: str):
        self.orders_url = orders_url.rstrip("/")
        self.availability_url = availability_url.rstrip("/")
        self.internal_key = internal_key

    def _get(self, url: str) -> dict:
        try:
            with urlopen(Request(url, headers={"X-Internal-Key": self.internal_key}), timeout=2) as response:
                return json.load(response)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise AuthorizationUnavailable("Authorization service unavailable") from exc

    def order_owner(self, order_id: UUID) -> UUID:
        try:
            return UUID(self._get(f"{self.orders_url}/internal/orders/{order_id}")["attendee_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthorizationUnavailable("Authorization response invalid") from exc

    def event_organizer(self, hold_id: UUID) -> UUID:
        try:
            hold = self._get(f"{self.availability_url}/holds/{hold_id}")
            event = self._get(f"{self.availability_url}/internal/ticket-types/{hold['ticket_type_id']}/event")
            return UUID(event["organizer_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthorizationUnavailable("Authorization response invalid") from exc


def access_checker() -> AccessChecker:
    order_url, availability_url, key = (os.getenv(name) for name in ("ORDER_SERVICE_URL", "AVAILABILITY_URL", "EVENTHUB_INTERNAL_KEY"))
    if not order_url or not availability_url or not key:
        raise HTTPException(503, "Authorization services are not configured")
    return AccessChecker(order_url, availability_url, key)
