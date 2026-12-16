"""Development payment provider simulator; not a real payment gateway."""
import os
import time
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from app.domain import PaymentConflict, PaymentNotFound
from app.repository import PostgresPayments
from app.security import require_internal

app = FastAPI(title="EventHub simulated payment provider", version="0.1.0")


def repository():
    url = os.getenv("PAYMENTS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Payments database is not configured")
    return PostgresPayments(url)


class ChargeRequest(BaseModel):
    order_id: UUID
    amount_minor: int = Field(gt=0, strict=True)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    simulation: Literal["success", "decline", "timeout_after_charge"] = "success"


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.post("/charges", status_code=201, dependencies=[Depends(require_internal)])
def charge(body: ChargeRequest, key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    try:
        result = repo.charge(body.order_id, body.amount_minor, body.currency, key, "DECLINED" if body.simulation == "decline" else "SUCCEEDED")
    except PaymentConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if body.simulation == "timeout_after_charge":
        time.sleep(3)
    return result


@app.get("/charges/{charge_id}", dependencies=[Depends(require_internal)])
def get_charge(charge_id: UUID, repo: Annotated[PostgresPayments, Depends(repository)]):
    result = repo.get(charge_id)
    if result is None:
        raise HTTPException(404, "Charge not found")
    return result


@app.get("/charge-lookup", dependencies=[Depends(require_internal)])
def get_by_key(key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    result = repo.by_key(key)
    if result is None:
        raise HTTPException(404, "Charge not found")
    return result


class RefundRequest(BaseModel):
    charge_id: UUID
    simulation: Literal["success", "timeout_after_refund"] = "success"


@app.post("/refunds", status_code=201, dependencies=[Depends(require_internal)])
def refund(body: RefundRequest, key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    try:
        result = repo.refund(body.charge_id, key)
    except PaymentNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except PaymentConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if body.simulation == "timeout_after_refund":
        time.sleep(3)
    return result


@app.get("/refund-lookup", dependencies=[Depends(require_internal)])
def refund_lookup(key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    result = repo.refund_by_key(key)
    if result is None:
        raise HTTPException(404, "Refund not found")
    return result


@app.get("/refunds/{refund_id}", dependencies=[Depends(require_internal)])
def get_refund(refund_id: UUID, repo: Annotated[PostgresPayments, Depends(repository)]):
    result = repo.get_refund(refund_id)
    if result is None:
        raise HTTPException(404, "Refund not found")
    return result
