"""Owner-scoped notification and preference use cases."""
from typing import Protocol
from uuid import UUID


class Actor(Protocol):
    user_id: UUID


class NotificationStore(Protocol):
    def messages(self, user_id: UUID) -> list[dict]: ...
    def simulated_emails(self, user_id: UUID) -> list[dict]: ...
    def email_preference(self, user_id: UUID) -> dict: ...
    def set_email_preference(self, user_id: UUID, enabled: bool) -> dict: ...


def inbox(store: NotificationStore, actor: Actor) -> list[dict]:
    return store.messages(actor.user_id)


def simulated_email_inbox(store: NotificationStore, actor: Actor) -> list[dict]:
    return store.simulated_emails(actor.user_id)


def email_preference(store: NotificationStore, actor: Actor) -> dict:
    return store.email_preference(actor.user_id)


def set_email_preference(store: NotificationStore, actor: Actor, enabled: bool) -> dict:
    if type(enabled) is not bool:
        raise ValueError("Email preference must be a boolean")
    return store.set_email_preference(actor.user_id, enabled)
