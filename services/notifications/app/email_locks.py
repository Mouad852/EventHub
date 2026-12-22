"""Separate advisory-lock namespace for serializing email operations per user."""
from uuid import UUID

USER_LOCK_NAMESPACE = 1162690892


def user_lock_key(user_id):
    return int.from_bytes(UUID(str(user_id)).bytes[:4], "big", signed=True)
