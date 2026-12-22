"""Bearer-session verification and local service authentication."""
import hmac
import json
import os
from dataclasses import dataclass
from typing import Annotated
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID
from fastapi import Header, HTTPException


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    role: str


def current_user(authorization: Annotated[str | None, Header()] = None) -> Principal:
    if not authorization or not authorization.startswith("Bearer ") or len(authorization) <= 7:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    identity_url = os.getenv("IDENTITY_URL")
    if not identity_url:
        raise HTTPException(503, "Identity service is not configured")
    request = Request(identity_url.rstrip("/") + "/me", headers={"Authorization": authorization})
    try:
        with urlopen(request, timeout=2) as response:
            user = json.load(response)
        if user["blocked"] or user["role"] not in {"attendee", "organizer", "administrator"}:
            raise ValueError("Invalid identity")
        return Principal(UUID(user["user_id"]), user["role"])
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise HTTPException(401, "Invalid or expired session", headers={"WWW-Authenticate": "Bearer"}) from exc
        raise HTTPException(503, "Identity service unavailable") from exc
    except (URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, "Identity service unavailable") from exc


def require_internal(x_internal_key: Annotated[str | None, Header()] = None) -> None:
    expected = os.getenv("EVENTHUB_INTERNAL_KEY")
    if not expected:
        raise HTTPException(503, "Internal authentication is not configured")
    if not x_internal_key or not hmac.compare_digest(x_internal_key, expected):
        raise HTTPException(403, "Internal access denied")


def require_metrics_access(x_internal_key: Annotated[str | None, Header()] = None,
                           authorization: Annotated[str | None, Header()] = None) -> None:
    """Accept the existing internal credential or a separate scrape-only token."""
    internal = os.getenv("EVENTHUB_INTERNAL_KEY")
    metrics = os.getenv("PROMETHEUS_METRICS_TOKEN")
    if not internal and not metrics:
        raise HTTPException(503, "Metrics authentication is not configured")
    bearer = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
    if ((internal and x_internal_key and hmac.compare_digest(x_internal_key.encode(), internal.encode()))
        or (metrics and bearer and hmac.compare_digest(bearer.encode(), metrics.encode()))):
        return
    raise HTTPException(403, "Metrics access denied")
