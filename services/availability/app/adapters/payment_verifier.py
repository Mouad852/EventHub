import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

from app.domain.availability import VerifiedPayment, VerifiedRefund


from app.application.ports import PaymentVerificationUnavailable


class HttpPaymentVerifier:
    def __init__(self, base_url: str, timeout: float = 2.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get(self, charge_id: UUID) -> VerifiedPayment:
        try:
            key = os.getenv("EVENTHUB_INTERNAL_KEY")
            if not key:
                raise ValueError("Internal credential missing")
            request = Request(f"{self.base_url}/charges/{charge_id}", headers={"X-Internal-Key": key})
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.load(response)
            charge = VerifiedPayment(
                charge_id=UUID(payload["charge_id"]), order_id=UUID(payload["order_id"]),
                amount_minor=int(payload["amount_minor"]), currency=payload["currency"], status=payload["status"],
            )
            if charge.charge_id != charge_id:
                raise ValueError("Charge ID mismatch")
            return charge
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
            raise PaymentVerificationUnavailable("Could not verify payment") from exc

    def get_refund(self, refund_id: UUID) -> VerifiedRefund:
        try:
            key = os.getenv("EVENTHUB_INTERNAL_KEY")
            if not key:
                raise ValueError("Internal credential missing")
            request = Request(f"{self.base_url}/refunds/{refund_id}", headers={"X-Internal-Key": key})
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.load(response)
            refund = VerifiedRefund(UUID(payload["refund_id"]), UUID(payload["charge_id"]), payload["status"])
            if refund.refund_id != refund_id:
                raise ValueError("Refund ID mismatch")
            return refund
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
            raise PaymentVerificationUnavailable("Could not verify refund") from exc
