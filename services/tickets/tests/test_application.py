"""Exercise ticket policies without FastAPI, PostgreSQL or network access."""
from uuid import uuid4

import pytest

from app.application import tickets
from app.application.ports import AuthorizationUnavailable, InvalidReservation, VerificationUnavailable
from app.domain import Conflict, Ticket


class Repository:
    def __init__(self, ticket):
        self.ticket = ticket
        self.issues = []
        self.checkins = []
        self.listed = []

    def issue(self, *args):
        self.issues.append(args)
        return [self.ticket]

    def get(self, _):
        return self.ticket

    def get_by_code(self, _):
        return self.ticket

    def list_for_order(self, order_id):
        self.listed.append(order_id)
        return [self.ticket]

    def check_in(self, code):
        self.checkins.append(code)
        if self.ticket.status != "ISSUED":
            raise Conflict("Ticket is not available for check-in")
        return self.ticket


class Facts:
    def __init__(self, owner, organizer):
        self.owner, self.organizer = owner, organizer

    def order_owner(self, _):
        return self.owner

    def event_organizer(self, _):
        return self.organizer


@pytest.fixture
def setup():
    ticket = Ticket(uuid4(), uuid4(), uuid4(), "secret", "ISSUED")
    owner, organizer = uuid4(), uuid4()
    return Repository(ticket), Facts(owner, organizer), owner, organizer


@pytest.mark.parametrize("error", [InvalidReservation, VerificationUnavailable])
def test_failed_verification_never_issues_tickets(setup, error):
    repo, _, _, _ = setup
    class Verifier:
        def verify(self, _):
            raise error("verification failed")
    with pytest.raises(error):
        tickets.issue(repo, Verifier(), uuid4())
    assert repo.issues == []


def test_verified_reservation_is_passed_to_issuance(setup):
    repo, _, _, _ = setup
    order, hold, charge = uuid4(), uuid4(), uuid4()
    class Verifier:
        def verify(self, requested_hold):
            assert requested_hold == hold
            return order, charge, 2
    assert tickets.issue(repo, Verifier(), hold) == [repo.ticket]
    assert repo.issues == [(order, hold, charge, 2)]


def test_owner_checks_happen_before_ticket_list_is_read(setup):
    repo, facts, owner, _ = setup
    with pytest.raises(tickets.AccessDenied):
        tickets.list_for_order(repo, facts, tickets.Actor(uuid4(), "attendee"), repo.ticket.order_id)
    assert repo.listed == []
    assert tickets.get(repo, facts, tickets.Actor(owner, "attendee"), repo.ticket.ticket_id) == repo.ticket


def test_authorization_failure_does_not_read_list_or_check_in(setup):
    repo, facts, owner, organizer = setup
    class Unavailable:
        def order_owner(self, _): raise AuthorizationUnavailable("unavailable")
        def event_organizer(self, _): raise AuthorizationUnavailable("unavailable")
    with pytest.raises(AuthorizationUnavailable):
        tickets.list_for_order(repo, Unavailable(), tickets.Actor(owner, "attendee"), repo.ticket.order_id)
    with pytest.raises(AuthorizationUnavailable):
        tickets.check_in(repo, Unavailable(), tickets.Actor(organizer, "organizer"), repo.ticket.code)
    assert repo.listed == [] and repo.checkins == []


def test_only_event_organizer_or_admin_can_check_in(setup):
    repo, facts, owner, organizer = setup
    for actor in (tickets.Actor(owner, "attendee"), tickets.Actor(uuid4(), "organizer")):
        with pytest.raises(tickets.AccessDenied):
            tickets.check_in(repo, facts, actor, repo.ticket.code)
    assert repo.checkins == []
    tickets.check_in(repo, facts, tickets.Actor(organizer, "organizer"), repo.ticket.code)
    tickets.check_in(repo, facts, tickets.Actor(uuid4(), "administrator"), repo.ticket.code)
    assert repo.checkins == [repo.ticket.code, repo.ticket.code]


def test_administrator_access_does_not_depend_on_external_ownership_service(setup):
    repo, _, _, _ = setup
    class Unavailable:
        def order_owner(self, _): raise AssertionError("unexpected network lookup")
    assert tickets.get(repo, Unavailable(), tickets.Actor(uuid4(), "administrator"), repo.ticket.ticket_id) == repo.ticket
