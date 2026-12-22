import os
import psycopg
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool
from app.application import email_admin, notifications as notification_use_cases
from app.repository import NotificationRepository
from app.email_operations import DeliveryConflict, DeliveryNotFound, EmailOperations, SuppressionNotFound
from app.security import Principal, current_user, require_internal
from app.tracing import configure

app = FastAPI(title="EventHub Notifications")
configure("eventhub-notifications", app)

def repository():
    url = os.getenv("NOTIFICATIONS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Notifications database is not configured")
    return NotificationRepository(url)


def email_operations():
    url = os.getenv("NOTIFICATIONS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Notifications database is not configured")
    return EmailOperations(url)


def require_administrator(user: Annotated[Principal, Depends(current_user)]) -> Principal:
    try:
        email_admin.authorize_administrator(user)
    except email_admin.OperationsAccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc
    return user


def validate_pagination(limit: int, offset: int) -> None:
    try:
        email_admin.validate_pagination(limit, offset)
    except email_admin.InvalidPagination as exc:
        raise HTTPException(422, str(exc)) from exc

class Message(BaseModel):
    message_key: str = Field(min_length=1, max_length=100)
    order_id: UUID
    user_id: UUID
    event_id: UUID
    kind: Literal["confirmation", "cancellation", "reminder"]
    recipient_email: str = Field(min_length=3, max_length=254)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)

class Reminder(BaseModel):
    order_id: UUID
    user_id: UUID
    event_id: UUID
    due_at: datetime
    event_starts_at: datetime


class EmailReviewDecision(BaseModel):
    action: Literal["retry", "accepted", "cancel"]
    reason: str = Field(min_length=1, max_length=300)
    expected_updated_at: datetime
    confirmed_not_accepted: bool = False
    provider_message_id: str | None = Field(default=None, min_length=1, max_length=200,
                                             pattern=r"^[A-Za-z0-9._:-]+$")


class SuppressionClearDecision(BaseModel):
    reason: str = Field(min_length=1, max_length=300)
    expected_version: UUID
    confirmed_recipient_safe: StrictBool


class EmailPreferenceUpdate(BaseModel):
    email_enabled: StrictBool

@app.get("/health/live")
def live():
    return {"status": "alive"}

@app.get("/messages")
def messages(user: Annotated[Principal, Depends(current_user)], repo: Annotated[NotificationRepository, Depends(repository)]):
    return notification_use_cases.inbox(repo, user)


@app.get("/simulated-emails")
def simulated_emails(response: Response, user: Annotated[Principal, Depends(current_user)], repo: Annotated[NotificationRepository, Depends(repository)]):
    response.headers["Cache-Control"] = "no-store"
    return notification_use_cases.simulated_email_inbox(repo, user)


@app.get("/preferences")
def get_preferences(response: Response, user: Annotated[Principal, Depends(current_user)], repo: Annotated[NotificationRepository, Depends(repository)]):
    response.headers["Cache-Control"] = "no-store"
    return notification_use_cases.email_preference(repo, user)


@app.put("/preferences/email")
def set_email_preference(body: EmailPreferenceUpdate, response: Response, user: Annotated[Principal, Depends(current_user)],
                         repo: Annotated[NotificationRepository, Depends(repository)]):
    response.headers["Cache-Control"] = "no-store"
    return notification_use_cases.set_email_preference(repo, user, body.email_enabled)


@app.get("/admin/email-deliveries/review", tags=["operations"])
def list_email_review(admin: Annotated[Principal, Depends(require_administrator)],
                      ops: Annotated[EmailOperations, Depends(email_operations)], limit: int = 50, offset: int = 0):
    validate_pagination(limit, offset)
    return ops.list_review(limit, offset)


@app.post("/admin/email-deliveries/{message_id}/resolve", tags=["operations"])
def resolve_email(message_id: UUID, body: EmailReviewDecision,
                  admin: Annotated[Principal, Depends(require_administrator)],
                  ops: Annotated[EmailOperations, Depends(email_operations)]):
    try:
        return ops.resolve(message_id, admin.user_id, body.action, body.reason, body.expected_updated_at,
                           body.confirmed_not_accepted, body.provider_message_id)
    except DeliveryNotFound as exc:
        raise HTTPException(404, "Email delivery not found") from exc
    except DeliveryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except psycopg.errors.LockNotAvailable as exc:
        raise HTTPException(409, "Email delivery is being processed; try again") from exc


@app.get("/admin/email-deliveries/{message_id}/history", tags=["operations"])
def email_history(message_id: UUID, admin: Annotated[Principal, Depends(require_administrator)],
                  ops: Annotated[EmailOperations, Depends(email_operations)], limit: int = 50, offset: int = 0):
    validate_pagination(limit, offset)
    try:
        return ops.history(message_id, limit, offset)
    except DeliveryNotFound as exc:
        raise HTTPException(404, "Email delivery not found") from exc


@app.get("/admin/email-deliveries/{message_id}/events", tags=["operations"])
def email_feedback(message_id: UUID, admin: Annotated[Principal, Depends(require_administrator)],
                   ops: Annotated[EmailOperations, Depends(email_operations)], limit: int = 50, offset: int = 0):
    validate_pagination(limit, offset)
    try:
        return ops.feedback(message_id, limit, offset)
    except DeliveryNotFound as exc:
        raise HTTPException(404, "Email delivery not found") from exc


@app.get("/admin/email-suppressions", tags=["operations"])
def list_email_suppressions(admin: Annotated[Principal, Depends(require_administrator)],
                            ops: Annotated[EmailOperations, Depends(email_operations)], limit: int = 50, offset: int = 0):
    validate_pagination(limit, offset)
    return ops.list_suppressions(limit, offset)


@app.post("/admin/email-suppressions/{user_id}/clear", tags=["operations"])
def clear_email_suppression(user_id: UUID, body: SuppressionClearDecision,
                            admin: Annotated[Principal, Depends(require_administrator)],
                            ops: Annotated[EmailOperations, Depends(email_operations)]):
    try:
        return ops.clear_suppression(user_id, admin.user_id, body.expected_version, body.reason, body.confirmed_recipient_safe)
    except SuppressionNotFound as exc:
        raise HTTPException(404, "Email suppression not found") from exc
    except DeliveryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except psycopg.errors.LockNotAvailable as exc:
        raise HTTPException(409, "Email suppression is being updated; try again") from exc


@app.get("/admin/email-suppressions/{user_id}/history", tags=["operations"])
def email_suppression_history(user_id: UUID, admin: Annotated[Principal, Depends(require_administrator)],
                              ops: Annotated[EmailOperations, Depends(email_operations)], limit: int = 50, offset: int = 0):
    validate_pagination(limit, offset)
    return ops.suppression_history(user_id, limit, offset)

@app.post("/internal/messages", dependencies=[Depends(require_internal)])
def send(body: Message, repo: Annotated[NotificationRepository, Depends(repository)]):
    try:
        return repo.send(body)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

@app.post("/internal/reminders", dependencies=[Depends(require_internal)])
def schedule(body: Reminder, repo: Annotated[NotificationRepository, Depends(repository)]):
    return repo.schedule(body)

@app.post("/internal/reminders/{order_id}/cancel", dependencies=[Depends(require_internal)])
def cancel(order_id: UUID, repo: Annotated[NotificationRepository, Depends(repository)]):
    repo.cancel(order_id)
    return {"status": "cancelled"}

@app.post("/internal/orders/{order_id}/redact", dependencies=[Depends(require_internal)])
def redact(order_id: UUID, repo: Annotated[NotificationRepository, Depends(repository)]):
    repo.redact(order_id)
    return {"status": "redacted"}
