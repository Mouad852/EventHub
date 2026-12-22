from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application import notifications


class Store:
    def __init__(self):
        self.data = {}
        self.preferences = {}

    def messages(self, user_id):
        return self.data.get(user_id, [])

    def simulated_emails(self, user_id):
        return self.data.get(user_id, [])

    def email_preference(self, user_id):
        return {"email_enabled": self.preferences.get(user_id, False)}

    def set_email_preference(self, user_id, enabled):
        self.preferences[user_id] = enabled
        return {"email_enabled": enabled}


def test_inboxes_are_scoped_to_authenticated_actor():
    store = Store()
    owner, other = SimpleNamespace(user_id=uuid4()), SimpleNamespace(user_id=uuid4())
    store.data[owner.user_id] = [{"subject": "private"}]
    assert notifications.inbox(store, owner) == [{"subject": "private"}]
    assert notifications.inbox(store, other) == []
    assert notifications.simulated_email_inbox(store, other) == []


def test_preferences_are_per_actor_and_reject_non_boolean():
    store = Store()
    owner, other = SimpleNamespace(user_id=uuid4()), SimpleNamespace(user_id=uuid4())
    assert notifications.set_email_preference(store, owner, True) == {"email_enabled": True}
    assert notifications.email_preference(store, other) == {"email_enabled": False}
    with pytest.raises(ValueError, match="boolean"):
        notifications.set_email_preference(store, owner, "false")
    assert notifications.email_preference(store, owner) == {"email_enabled": True}
