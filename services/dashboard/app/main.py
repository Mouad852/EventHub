"""Organizer dashboard backed by an event-derived PostgreSQL projection."""
import os
from typing import Annotated
from uuid import UUID
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from app.application import dashboard as dashboard_use_cases
from app.adapters.http_sources import HttpProjectionSources
from app.projection import DashboardProjection
from app.security import Principal, current_user

app = FastAPI(title="EventHub Organizer Dashboard", version="0.1.0")


@app.exception_handler(dashboard_use_cases.DashboardAccessDenied)
def dashboard_access_denied_handler(_request, exc):
    return JSONResponse(
        status_code=403,
        content={"detail": str(exc)},
    )


@app.exception_handler(dashboard_use_cases.SourceUnavailable)
def source_unavailable_handler(_request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(dashboard_use_cases.SourceNotFound)
def source_not_found_handler(_request, exc):
    return JSONResponse(status_code=404, content={"detail": str(exc)})

def projector() -> DashboardProjection:
    url = os.getenv("DASHBOARD_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Dashboard database is not configured")
    return DashboardProjection(url)


def projection_sources() -> HttpProjectionSources:
    return HttpProjectionSources(os.getenv("ORDERS_URL"), os.getenv("AVAILABILITY_URL"),
                                 os.getenv("TICKETS_URL"), os.getenv("EVENTHUB_INTERNAL_KEY"))


@app.get("/health/live")
def live():
    return {"status":"alive"}


@app.get("/events/{event_id}")
def event_dashboard(event_id: UUID, user: Annotated[Principal, Depends(current_user)], projection: Annotated[DashboardProjection, Depends(projector)], sources: Annotated[HttpProjectionSources, Depends(projection_sources)]):
    return dashboard_use_cases.get_event_dashboard(
        projection, user, event_id, sources.get_organizer
    )


@app.post("/rebuild")
def rebuild(user: Annotated[Principal, Depends(current_user)], projection: Annotated[DashboardProjection, Depends(projector)], sources: Annotated[HttpProjectionSources, Depends(projection_sources)]):
    try:
        count = dashboard_use_cases.rebuild_projection(projection, user, sources.fetch_events)
        return {"events_replayed": count}
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(500, "Projection replay failed") from exc
