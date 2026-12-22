from uuid import uuid4

import pytest

from app.application import paid_holds
from app.application.ports import PaymentVerificationUnavailable
from app.domain.availability import VerifiedPayment, VerifiedRefund


@pytest.mark.parametrize("operation,lookup,repository_method", [
    (paid_holds.commit, "get", "commit_hold"),
    (paid_holds.release_declined, "get", "release_declined"),
    (paid_holds.prepare_compensation, "get", "prepare_compensation"),
    (paid_holds.release_refunded, "get_refund", "release_refunded"),
])
def test_verified_fact_is_passed_to_correct_repository_operation(operation, lookup, repository_method):
    hold_id, proof_id = uuid4(), uuid4()
    proof = (VerifiedRefund(proof_id, uuid4(), "SUCCEEDED") if lookup == "get_refund"
             else VerifiedPayment(proof_id, uuid4(), 300, "MAD", "SUCCEEDED"))
    calls = []
    class Verifier:
        def get(self, value): calls.append(("get", value)); return proof
        def get_refund(self, value): calls.append(("get_refund", value)); return proof
    class Repository:
        def __getattr__(self, name):
            def save(*args):
                calls.append((name, *args))
                return "saved"
            return save
    assert operation(Repository(), Verifier(), hold_id, proof_id) == "saved"
    assert calls == [(lookup, proof_id), (repository_method, hold_id, proof)]


@pytest.mark.parametrize("operation", [paid_holds.commit, paid_holds.release_declined,
                                       paid_holds.prepare_compensation, paid_holds.release_refunded])
def test_provider_failure_never_changes_hold(operation):
    class Verifier:
        def get(self, _): raise PaymentVerificationUnavailable("unavailable")
        def get_refund(self, _): raise PaymentVerificationUnavailable("unavailable")
    class Repository:
        def __getattr__(self, _):
            raise AssertionError("repository must not be called")
    with pytest.raises(PaymentVerificationUnavailable):
        operation(Repository(), Verifier(), uuid4(), uuid4())
