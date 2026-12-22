"""HTTP adapter for the booking application's remote-service port."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.application.booking import RemoteError
from app.circuit_breaker import CircuitBreaker, CircuitOpen


class HttpServices:
    def __init__(self, availability_url: str, payment_url: str, ticket_url: str, timeout: float = 2, simulation: str = "success", payment_breaker=None):
        self.availability = availability_url.rstrip("/")
        self.payment = payment_url.rstrip("/")
        self.tickets = ticket_url.rstrip("/")
        self.timeout = timeout
        self.simulation = simulation
        self.payment_breaker = payment_breaker if payment_breaker is not None else CircuitBreaker()

    def request(self, service: str, url: str, body: dict | None = None, headers: dict | None = None):
        internal_key = os.getenv("EVENTHUB_INTERNAL_KEY")
        if not internal_key:
            raise RemoteError(service, None)
        data = json.dumps(body).encode() if body is not None else None
        request = Request(url, data=data, headers={"Content-Type": "application/json", "X-Internal-Key": internal_key, **(headers or {})}, method="POST" if data else "GET")
        permit = None
        if service == "payment":
            try:
                permit = self.payment_breaker.before_call()
            except CircuitOpen as exc:
                raise RemoteError(service, None) from exc
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.load(response)
            if permit is not None:
                self.payment_breaker.succeeded(permit)
            return payload
        except HTTPError as exc:
            if permit is not None:
                if exc.code in (408, 429) or exc.code >= 500:
                    self.payment_breaker.failed(permit)
                else:
                    self.payment_breaker.succeeded(permit)
            raise RemoteError(service, exc.code) from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            if permit is not None:
                self.payment_breaker.failed(permit)
            raise RemoteError(service, None) from exc
        except Exception:
            if permit is not None:
                self.payment_breaker.failed(permit)
            raise

    def hold(self, order):
        return self.request("availability", self.availability + "/holds", {"order_id": str(order.order_id), "event_id": str(order.event_id), "ticket_type_id": str(order.ticket_type_id), "quantity": order.quantity})

    def begin_payment(self, hold_id):
        return self.request("availability", f"{self.availability}/holds/{hold_id}/begin-payment", {})

    def charge(self, order, context):
        key = f"order-charge-{order.order_id}"
        try:
            return self.request("payment", self.payment + "/charge-lookup", headers={"Idempotency-Key": key})
        except RemoteError as exc:
            if exc.status != 404:
                raise
        return self.request("payment", self.payment + "/charges", {"order_id": str(order.order_id), "amount_minor": context["unit_price_minor"] * order.quantity, "currency": context["currency"], "simulation": self.simulation}, {"Idempotency-Key": key})

    def commit(self, context):
        return self.request("availability", f"{self.availability}/holds/{context['hold_id']}/commit", {"charge_id": context["charge_id"]})

    def prepare_compensation(self, context):
        return self.request("availability", f"{self.availability}/holds/{context['hold_id']}/prepare-compensation", {"charge_id":context["charge_id"]})

    def release_declined(self, context):
        return self.request("availability", f"{self.availability}/holds/{context['hold_id']}/release-declined", {"charge_id": context["charge_id"]})

    def issue(self, context):
        return self.request("tickets", self.tickets + "/issues", {"hold_id": context["hold_id"]})

    def cancel_tickets(self, order, context):
        return self.request("tickets", f"{self.tickets}/orders/{order.order_id}/cancel-tickets", {"force": bool(context.get("organizer_cancel"))})

    def block_issuance(self, order, context):
        return self.request("tickets", f"{self.tickets}/internal/orders/{order.order_id}/block-issuance", {"hold_id":context["hold_id"], "charge_id":context["charge_id"]})

    def refund(self, order, context):
        key = f"order-refund-{order.order_id}"
        try:
            return self.request("payment", self.payment + "/refund-lookup", headers={"Idempotency-Key": key})
        except RemoteError as exc:
            if exc.status != 404:
                raise
        return self.request("payment", self.payment + "/refunds", {"charge_id": context["charge_id"]}, {"Idempotency-Key": key})

    def release_refunded(self, context):
        return self.request("availability", f"{self.availability}/holds/{context['hold_id']}/release-refunded", {"refund_id": context["refund_id"]})

