"""Identity authorization and orchestration without a database or web framework."""
from uuid import uuid4

import pytest

from app.application import accounts
from app.domain import AccessDenied, Conflict, User


class Repo:
    def __init__(self):
        self.calls = []

    def register(self, *args):
        self.calls.append(("register", *args))
        return "registered"

    def set_blocked(self, *args):
        self.calls.append(("set_blocked", *args))
        return "updated"

    def list_users(self, *args):
        self.calls.append(("list_users", *args))
        return []

    def update_profile(self, *args):
        self.calls.append(("update_profile", *args))
        return "updated"


def user(role, blocked=False):
    return User(uuid4(), "user@example.test", "User", role, blocked)


def test_public_registration_never_creates_administrator():
    repo = Repo()
    with pytest.raises(ValueError, match="registration role"):
        accounts.register(repo, "user@example.test", "User", "password", "administrator")
    assert repo.calls == []
    assert accounts.register(repo, "user@example.test", "User", "password", "organizer") == "registered"


def test_only_unblocked_administrator_can_change_account_status():
    repo, target = Repo(), uuid4()
    for actor in (user("attendee"), user("organizer"), user("administrator", blocked=True)):
        with pytest.raises(AccessDenied):
            accounts.set_blocked(repo, actor, target, True)
    assert repo.calls == []
    admin = user("administrator")
    assert accounts.set_blocked(repo, admin, target, True) == "updated"
    assert accounts.set_blocked(repo, admin, target, False) == "updated"
    assert repo.calls == [("set_blocked", target, True), ("set_blocked", target, False)]


def test_administrator_cannot_block_own_account():
    repo, admin = Repo(), user("administrator")
    with pytest.raises(Conflict, match="own account"):
        accounts.set_blocked(repo, admin, admin.user_id, True)
    assert repo.calls == []


def test_admin_list_checks_role_and_pagination_before_read():
    repo, admin = Repo(), user("administrator")
    with pytest.raises(AccessDenied):
        accounts.list_users(repo, user("attendee"), 10, 0)
    for limit, offset in ((0, 0), (101, 0), (10, -1)):
        with pytest.raises(ValueError):
            accounts.list_users(repo, admin, limit, offset)
    assert repo.calls == []
    assert accounts.list_users(repo, admin, 100, 0) == []


def test_profile_update_is_scoped_to_current_user():
    repo, actor = Repo(), user("attendee")
    assert accounts.update_profile(repo, actor, "New name") == "updated"
    assert repo.calls == [("update_profile", actor.user_id, "New name")]
