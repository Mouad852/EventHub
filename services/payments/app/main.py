"""Development payment provider simulator; not a real payment gateway."""
import os
import time
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from app.domain import PaymentConflict, PaymentNotFound
from app.application import payments as use_cases
from app.repository import PostgresPayments
from app.security import require_internal
from app.tracing import configure

app = FastAPI(title="EventHub simulated payment provider", version="0.1.0")
configure("eventhub-payments", app)


@app.exception_handler(PaymentNotFound)
def payment_not_found(_request, exc):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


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
        result = use_cases.charge(repo, body.order_id, body.amount_minor, body.currency, key, body.simulation)
    except PaymentConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if body.simulation == "timeout_after_charge":
        time.sleep(3)
    return result


@app.get("/charges/{charge_id}", dependencies=[Depends(require_internal)])
def get_charge(charge_id: UUID, repo: Annotated[PostgresPayments, Depends(repository)]):
    return use_cases.get_charge(repo, charge_id)


@app.get("/charge-lookup", dependencies=[Depends(require_internal)])
def get_by_key(key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    return use_cases.charge_by_key(repo, key)


class RefundRequest(BaseModel):
    charge_id: UUID
    simulation: Literal["success", "timeout_after_refund"] = "success"


@app.post("/refunds", status_code=201, dependencies=[Depends(require_internal)])
def refund(body: RefundRequest, key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    try:
        result = use_cases.refund(repo, body.charge_id, key)
    except PaymentNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except PaymentConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if body.simulation == "timeout_after_refund":
        time.sleep(3)
    return result


@app.get("/refund-lookup", dependencies=[Depends(require_internal)])
def refund_lookup(key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)], repo: Annotated[PostgresPayments, Depends(repository)]):
    return use_cases.refund_by_key(repo, key)


@app.get("/refunds/{refund_id}", dependencies=[Depends(require_internal)])
def get_refund(refund_id: UUID, repo: Annotated[PostgresPayments, Depends(repository)]):
    return use_cases.get_refund(repo, refund_id)
