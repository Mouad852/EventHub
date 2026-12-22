from uuid import uuid4

from fastapi.testclient import TestClient

from app.domain import Charge, Refund
from app.main import app, repository
from app.security import require_internal


def test_timeout_simulation_delays_only_after_charge_and_refund_are_saved(monkeypatch):
    import app.main as main
    calls = []
    charge_id = uuid4()
    class Repo:
        def charge(self, order, amount, currency, key, status):
            calls.append("charge saved")
            return Charge(charge_id, order, amount, currency, status)
        def refund(self, charge, key):
            calls.append("refund saved")
            return Refund(uuid4(), charge, "SUCCEEDED")
    monkeypatch.setattr(main.time, "sleep", lambda _: calls.append("response delayed"))
    app.dependency_overrides[repository] = lambda: Repo()
    app.dependency_overrides[require_internal] = lambda: None
    try:
        with TestClient(app) as client:
            charge = client.post("/charges", headers={"Idempotency-Key": "charge-key"},
                                 json={"order_id": str(uuid4()), "amount_minor": 500, "currency": "MAD", "simulation": "timeout_after_charge"})
            refund = client.post("/refunds", headers={"Idempotency-Key": "refund-key"},
                                 json={"charge_id": str(charge_id), "simulation": "timeout_after_refund"})
        assert charge.status_code == refund.status_code == 201
        assert calls == ["charge saved", "response delayed", "refund saved", "response delayed"]
    finally:
        app.dependency_overrides.clear()


def test_missing_charge_and_refund_are_reported_as_404():
    class EmptyRepo:
        def get(self, _): return None
        def refund_by_key(self, _): return None
    app.dependency_overrides[repository] = lambda: EmptyRepo()
    app.dependency_overrides[require_internal] = lambda: None
    try:
        with TestClient(app) as client:
            charge = client.get(f"/charges/{uuid4()}")
            refund = client.get("/refund-lookup", headers={"Idempotency-Key": "missing"})
        assert charge.status_code == refund.status_code == 404
        assert charge.json()["detail"] == "Charge not found"
        assert refund.json()["detail"] == "Refund not found"
    finally:
        app.dependency_overrides.clear()
