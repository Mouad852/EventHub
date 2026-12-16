import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import UUID


class VerificationUnavailable(Exception):
    pass


class InvalidReservation(Exception):
    pass


class HttpReservationVerifier:
    def __init__(self, availability_url: str, payment_url: str, timeout: float = 2):
        self.availability_url = availability_url.rstrip("/")
        self.payment_url = payment_url.rstrip("/")
        self.timeout = timeout

    def verify(self, hold_id: UUID) -> tuple[UUID, UUID, int]:
        try:
            key = os.getenv("EVENTHUB_INTERNAL_KEY")
            if not key:
                raise ValueError("Internal credential missing")
            with urlopen(Request(f"{self.availability_url}/holds/{hold_id}", headers={"X-Internal-Key": key}), timeout=self.timeout) as response:
                hold = json.load(response)
            if hold["status"] != "SOLD" or not hold["payment_charge_id"]:
                raise InvalidReservation("Hold is not paid and committed")
            charge_id, order_id = UUID(hold["payment_charge_id"]), UUID(hold["order_id"])
            if UUID(hold["hold_id"]) != hold_id:
                raise InvalidReservation("Hold does not match")
            with urlopen(Request(f"{self.payment_url}/charges/{charge_id}", headers={"X-Internal-Key": key}), timeout=self.timeout) as response:
                payment = json.load(response)
            if (UUID(payment["charge_id"]) != charge_id or UUID(payment["order_id"]) != order_id
                or payment["status"] != "SUCCEEDED" or payment["amount_minor"] != hold["unit_price_minor"] * hold["quantity"]
                or payment["currency"] != hold["currency"]):
                raise InvalidReservation("Payment does not match the reservation")
            return order_id, charge_id, hold["quantity"]
        except (URLError, TimeoutError, OSError, ValueError, TypeError, KeyError) as exc:
            raise VerificationUnavailable("Could not verify reservation and payment") from exc
