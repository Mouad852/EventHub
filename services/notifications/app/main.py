import os
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from app.repository import NotificationRepository
from app.security import Principal, current_user, require_internal
from app.tracing import configure

app = FastAPI(title="EventHub Notifications")
configure("eventhub-notifications", app)

def repository():
    url = os.getenv("NOTIFICATIONS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Notifications database is not configured")
    return NotificationRepository(url)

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

@app.get("/health/live")
def live():
    return {"status": "alive"}

@app.get("/messages")
def messages(user: Annotated[Principal, Depends(current_user)], repo: Annotated[NotificationRepository, Depends(repository)]):
    return repo.messages(user.user_id)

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
