"""Organizer dashboard backed by an event-derived PostgreSQL projection."""
import json
import os
from typing import Annotated
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID
from fastapi import Depends, FastAPI, HTTPException
from app.projection import DashboardProjection
from app.security import Principal, current_user

app = FastAPI(title="EventHub Organizer Dashboard", version="0.1.0")


def projector() -> DashboardProjection:
    url = os.getenv("DASHBOARD_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Dashboard database is not configured")
    return DashboardProjection(url)


def source_get(url: str):
    key = os.getenv("EVENTHUB_INTERNAL_KEY")
    if not key:
        raise HTTPException(503, "Internal authentication is not configured")
    try:
        with urlopen(Request(url, headers={"X-Internal-Key":key}), timeout=10) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(404, "Event not found") from exc
        raise HTTPException(503, "Source service unavailable") from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise HTTPException(503, "Source service unavailable") from exc


def source_urls():
    orders, availability = os.getenv("ORDERS_URL"), os.getenv("AVAILABILITY_URL")
    if not orders or not availability:
        raise HTTPException(503, "Projection sources are not configured")
    return orders.rstrip("/"), availability.rstrip("/")


@app.get("/health/live")
def live():
    return {"status":"alive"}


@app.get("/events/{event_id}")
def event_dashboard(event_id: UUID, user: Annotated[Principal, Depends(current_user)], projection: Annotated[DashboardProjection, Depends(projector)]):
    _, availability = source_urls()
    event = source_get(f"{availability}/internal/events/{event_id}")
    try:
        organizer = UUID(event["organizer_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(503, "Event ownership is unavailable") from exc
    if user.role != "administrator" and (user.role != "organizer" or user.user_id != organizer):
        raise HTTPException(403, "Event dashboard access denied")
    return projection.get_event(event_id)


@app.post("/rebuild")
def rebuild(user: Annotated[Principal, Depends(current_user)], projection: Annotated[DashboardProjection, Depends(projector)]):
    if user.role != "administrator":
        raise HTTPException(403, "Administrator role required")
    orders, availability = source_urls()
    def fetch():
        order_events = source_get(f"{orders}/internal/projection/events")
        inventory_events = source_get(f"{availability}/internal/projection/events")
        if not isinstance(order_events, list) or not isinstance(inventory_events, list):
            raise HTTPException(503, "Projection source response is invalid")
        return order_events + inventory_events
    try:
        return {"events_replayed":projection.rebuild(fetch)}
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(500, "Projection replay failed") from exc
