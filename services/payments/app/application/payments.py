"""Simulated charge and refund use cases, independent of HTTP and storage."""
from typing import Literal
from uuid import UUID

from app.application.ports import PaymentRepository
from app.domain import Charge, PaymentNotFound, Refund


def charge(repo: PaymentRepository, order_id: UUID, amount_minor: int, currency: str,
           key: str, simulation: Literal["success", "decline", "timeout_after_charge"]) -> Charge:
    outcome = "DECLINED" if simulation == "decline" else "SUCCEEDED"
    return repo.charge(order_id, amount_minor, currency, key, outcome)


def refund(repo: PaymentRepository, charge_id: UUID, key: str) -> Refund:
    return repo.refund(charge_id, key)


def get_charge(repo: PaymentRepository, charge_id: UUID) -> Charge:
    result = repo.get(charge_id)
    if result is None:
        raise PaymentNotFound("Charge not found")
    return result


def charge_by_key(repo: PaymentRepository, key: str) -> Charge:
    result = repo.by_key(key)
    if result is None:
        raise PaymentNotFound("Charge not found")
    return result


def get_refund(repo: PaymentRepository, refund_id: UUID) -> Refund:
    result = repo.get_refund(refund_id)
    if result is None:
        raise PaymentNotFound("Refund not found")
    return result


def refund_by_key(repo: PaymentRepository, key: str) -> Refund:
    result = repo.refund_by_key(key)
    if result is None:
        raise PaymentNotFound("Refund not found")
    return result
