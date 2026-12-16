"""Durable, retryable order booking orchestration for the local development system."""
import json
import logging
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.order import Order, OrderEvent

LOG = logging.getLogger("booking-worker")
TERMINAL = {"COMPLETED", "CANCELLED"}


class RemoteError(Exception):
    def __init__(self, service: str, status: int | None):
        super().__init__(f"{service} request failed ({status or 'unavailable'})")
        self.service = service
        self.status = status


class HttpServices:
    def __init__(self, availability_url: str, payment_url: str, ticket_url: str, timeout: float = 2, simulation: str = "success"):
        self.availability = availability_url.rstrip("/")
        self.payment = payment_url.rstrip("/")
        self.tickets = ticket_url.rstrip("/")
        self.timeout = timeout
        self.simulation = simulation

    def request(self, service: str, url: str, body: dict | None = None, headers: dict | None = None):
        internal_key = os.getenv("EVENTHUB_INTERNAL_KEY")
        if not internal_key:
            raise RemoteError(service, None)
        data = json.dumps(body).encode() if body is not None else None
        request = Request(url, data=data, headers={"Content-Type": "application/json", "X-Internal-Key": internal_key, **(headers or {})}, method="POST" if data else "GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RemoteError(service, exc.code) from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise RemoteError(service, None) from exc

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

    def release_declined(self, context):
        return self.request("availability", f"{self.availability}/holds/{context['hold_id']}/release-declined", {"charge_id": context["charge_id"]})

    def issue(self, context):
        return self.request("tickets", self.tickets + "/issues", {"hold_id": context["hold_id"]})

    def cancel_tickets(self, order, context):
        return self.request("tickets", f"{self.tickets}/orders/{order.order_id}/cancel-tickets", {"force": bool(context.get("organizer_cancel"))})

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


class BookingWorker:
    def __init__(self, database_url: str, services: HttpServices):
        self.database_url = database_url
        self.services = services

    def run_once(self) -> bool:
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            saga = connection.execute(
                """SELECT * FROM booking_sagas WHERE stage NOT IN ('COMPLETED','CANCELLED')
                   AND next_attempt_at <= clock_timestamp() ORDER BY next_attempt_at
                   FOR UPDATE SKIP LOCKED LIMIT 1"""
            ).fetchone()
            if not saga:
                return False
            rows = connection.execute("SELECT event_type,schema_version,payload FROM order_events WHERE order_id=%s ORDER BY sequence_number", (saga["order_id"],)).fetchall()
            order = Order.replay([OrderEvent(r["event_type"], r["schema_version"], r["payload"]) for r in rows])
            context = dict(saga["context"])
            try:
                stage, event_name, event_data = self._advance(saga["stage"], order, context)
            except RemoteError as exc:
                if (saga["stage"] == "HOLD" and exc.service == "availability" and exc.status in (404, 409)) or (saga["stage"] == "BEGIN" and exc.service == "availability" and exc.status == 409):
                    stage, event_name, event_data = "CANCELLED", "OrderCancelled", {"reason": "reservation_unavailable"}
                elif saga["stage"] == "CANCEL_TICKETS" and exc.service == "tickets" and exc.status == 409 and not context.get("organizer_cancel"):
                    stage, event_name, event_data = "COMPLETED", "CancellationRejected", {"reason": "ticket_already_used"}
                else:
                    attempts = saga["attempts"] + 1
                    delay = min(60, 2 ** min(attempts, 6))
                    connection.execute("""UPDATE booking_sagas SET attempts=%s, last_error=%s,
                        next_attempt_at=clock_timestamp() + make_interval(secs => %s), updated_at=clock_timestamp()
                        WHERE order_id=%s""", (attempts, str(exc), delay, order.order_id))
                    LOG.warning("Booking step will retry: stage=%s reason=%s", saga["stage"], exc)
                    return True
            if event_name:
                connection.execute("""INSERT INTO order_events(event_id,order_id,sequence_number,event_type,schema_version,payload)
                    VALUES (%s,%s,%s,%s,1,%s)""", (uuid4(), order.order_id, len(rows) + 1, event_name, Jsonb(event_data)))
            connection.execute("""UPDATE booking_sagas SET stage=%s, context=%s, attempts=0, last_error=NULL,
                next_attempt_at=clock_timestamp(), updated_at=clock_timestamp() WHERE order_id=%s""", (stage, Jsonb(context), order.order_id))
            return True

    def _advance(self, stage, order, context):
        if stage == "HOLD":
            hold = self.services.hold(order)
            if hold["status"] != "ACTIVE":
                return "CANCELLED", "OrderCancelled", {"reason": "hold_unavailable"}
            context.update({key: hold[key] for key in ("hold_id", "unit_price_minor", "currency")})
            return "BEGIN", "HoldAcquired", {"hold_id": context["hold_id"]}
        if stage == "BEGIN":
            self.services.begin_payment(context["hold_id"])
            return "CHARGE", "PaymentStarted", {"hold_id": context["hold_id"]}
        if stage == "CHARGE":
            charge = self.services.charge(order, context)
            if charge["order_id"] != str(order.order_id) or charge["amount_minor"] != context["unit_price_minor"] * order.quantity or charge["currency"] != context["currency"]:
                raise RemoteError("payment", None)
            context["charge_id"] = charge["charge_id"]
            if charge["status"] == "SUCCEEDED":
                return "COMMIT", "PaymentSucceeded", {"charge_id": charge["charge_id"]}
            if charge["status"] == "DECLINED":
                return "RELEASE", "PaymentDeclined", {"charge_id": charge["charge_id"]}
            raise RemoteError("payment", None)
        if stage == "RELEASE":
            self.services.release_declined(context)
            return "CANCELLED", "OrderCancelled", {"reason": "payment_declined"}
        if stage == "COMMIT":
            self.services.commit(context)
            return "ISSUE", None, None
        if stage == "ISSUE":
            tickets = self.services.issue(context)
            if len(tickets) != order.quantity or any(t["order_id"] != str(order.order_id) for t in tickets):
                raise RemoteError("tickets", None)
            context["ticket_ids"] = [t["ticket_id"] for t in tickets]
            return "CONFIRM", "TicketsIssued", {"ticket_ids": context["ticket_ids"]}
        if stage == "CONFIRM":
            return ("EVENT_CANCEL_REQUEST" if context.get("organizer_cancel") else "COMPLETED"), "OrderConfirmed", {}
        if stage == "EVENT_CANCEL_REQUEST":
            return "CANCEL_TICKETS", "CancellationRequested", {"reason": "event_cancelled"}
        if stage == "CANCEL_TICKETS":
            tickets = self.services.cancel_tickets(order, context)
            if len(tickets) != order.quantity or any(t["order_id"] != str(order.order_id) or t["status"] != "CANCELLED" for t in tickets):
                raise RemoteError("tickets", None)
            return "REFUND", "TicketsCancelled", {"ticket_ids": [t["ticket_id"] for t in tickets]}
        if stage == "REFUND":
            refund = self.services.refund(order, context)
            if refund["charge_id"] != context["charge_id"] or refund["status"] != "SUCCEEDED":
                raise RemoteError("payment", None)
            context["refund_id"] = refund["refund_id"]
            return "RELEASE_REFUNDED", "RefundSucceeded", {"refund_id": context["refund_id"]}
        if stage == "RELEASE_REFUNDED":
            self.services.release_refunded(context)
            return "CANCELLED", "OrderCancelled", {"reason": "attendee_cancellation"}
        raise ValueError(f"Unexpected saga stage: {stage}")


def main():
    logging.basicConfig(level=logging.INFO)
    required = ["ORDERS_DATABASE_URL", "AVAILABILITY_URL", "PAYMENT_PROVIDER_URL", "TICKETS_URL"]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing configuration: " + ", ".join(missing))
    worker = BookingWorker(os.environ[required[0]], HttpServices(os.environ[required[1]], os.environ[required[2]], os.environ[required[3]], simulation=os.getenv("PAYMENT_SIMULATION", "success")))
    while True:
        try:
            if not worker.run_once():
                time.sleep(1)
        except Exception:
            LOG.exception("Unexpected worker error; transaction rolled back")
            time.sleep(2)


if __name__ == "__main__":
    main()
