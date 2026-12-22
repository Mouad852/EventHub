from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.email_admin import (
    InvalidPagination,
    OperationsAccessDenied,
    authorize_administrator,
    validate_pagination,
)


def test_only_administrators_can_access_email_operations():
    authorize_administrator(SimpleNamespace(user_id=uuid4(), role="administrator"))
    for role in ("organizer", "attendee", "unknown"):
        with pytest.raises(OperationsAccessDenied, match="Administrator role required"):
            authorize_administrator(SimpleNamespace(user_id=uuid4(), role=role))


@pytest.mark.parametrize("limit,offset", [(1, 0), (100, 42)])
def test_pagination_accepts_valid_boundaries(limit, offset):
    validate_pagination(limit, offset)


@pytest.mark.parametrize("limit,offset", [(0, 0), (101, 0), (1, -1)])
def test_pagination_rejects_invalid_boundaries(limit, offset):
    with pytest.raises(InvalidPagination, match="Invalid pagination"):
        validate_pagination(limit, offset)
