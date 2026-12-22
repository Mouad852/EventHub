"""Account workflows independent of HTTP and the identity datastore."""
from typing import Protocol
from uuid import UUID

from app.domain import User, validate_administrator, validate_block, validate_pagination, validate_public_role


class IdentityPort(Protocol):
    session_seconds: int
    def register(self, email: str, display_name: str, password: str, role: str) -> User: ...
    def login(self, email: str, password: str) -> str | None: ...
    def authenticate(self, token: str) -> User | None: ...
    def revoke(self, token: str) -> None: ...
    def update_profile(self, user_id: UUID, display_name: str) -> User: ...
    def set_blocked(self, user_id: UUID, blocked: bool) -> User: ...
    def list_users(self, limit: int, offset: int) -> list[User]: ...
    def get_user(self, user_id: UUID) -> User | None: ...


def register(repo: IdentityPort, email: str, display_name: str, password: str, role: str) -> User:
    validate_public_role(role)
    return repo.register(email, display_name, password, role)


def login(repo: IdentityPort, email: str, password: str) -> str | None:
    return repo.login(email, password)


def authenticate(repo: IdentityPort, token: str) -> User | None:
    return repo.authenticate(token)


def logout(repo: IdentityPort, token: str) -> None:
    repo.revoke(token)


def update_profile(repo: IdentityPort, actor: User, display_name: str) -> User:
    return repo.update_profile(actor.user_id, display_name)


def set_blocked(repo: IdentityPort, actor: User, user_id: UUID, blocked: bool) -> User:
    validate_block(actor, user_id, blocked)
    return repo.set_blocked(user_id, blocked)


def list_users(repo: IdentityPort, actor: User, limit: int, offset: int) -> list[User]:
    validate_administrator(actor)
    validate_pagination(limit, offset)
    return repo.list_users(limit, offset)
