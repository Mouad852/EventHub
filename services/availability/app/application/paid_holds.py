"""Verify external payment facts before changing a reservation."""
from uuid import UUID

from app.application.ports import PaidHoldRepository, PaymentVerifier
from app.domain.availability import Hold


def commit(repo: PaidHoldRepository, verifier: PaymentVerifier, hold_id: UUID, charge_id: UUID) -> Hold:
    payment = verifier.get(charge_id)
    return repo.commit_hold(hold_id, payment)


def release_declined(repo: PaidHoldRepository, verifier: PaymentVerifier, hold_id: UUID, charge_id: UUID) -> Hold:
    payment = verifier.get(charge_id)
    return repo.release_declined(hold_id, payment)


def prepare_compensation(repo: PaidHoldRepository, verifier: PaymentVerifier, hold_id: UUID, charge_id: UUID) -> Hold:
    payment = verifier.get(charge_id)
    return repo.prepare_compensation(hold_id, payment)


def release_refunded(repo: PaidHoldRepository, verifier: PaymentVerifier, hold_id: UUID, refund_id: UUID) -> Hold:
    refund = verifier.get_refund(refund_id)
    return repo.release_refunded(hold_id, refund)
