from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from app.domain.availability import CapacityUnavailable, Conflict, Hold, NotFound, VerifiedPayment, VerifiedRefund


class PostgresAvailability:
    def __init__(self, database_url: str, hold_seconds: int = 600):
        if hold_seconds <= 0:
            raise ValueError("Hold duration must be positive")
        self.database_url = database_url
        self.hold_seconds = hold_seconds

    def add_inventory(self, ticket_type_id: UUID, event_id: UUID, capacity: int, price_minor: int, currency: str) -> None:
        with psycopg.connect(self.database_url) as conn:
            conn.execute("INSERT INTO ticket_inventory(ticket_type_id, event_id, capacity, price_minor, currency) VALUES (%s,%s,%s,%s,%s)",
                         (ticket_type_id, event_id, capacity, price_minor, currency))

    def get_hold(self, hold_id: UUID) -> Hold:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
        if not row:
            raise NotFound("Hold not found")
        return self._hold(row)

    def create_hold(self, order_id: UUID, ticket_type_id: UUID, quantity: int, event_id: UUID | None = None) -> Hold:
        if quantity <= 0:
            raise ValueError("Quantity must be positive")
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            # Lock by order first, then inventory, so retries cannot allocate twice.
            key = int.from_bytes(order_id.bytes[:8], "big", signed=True)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
            event = conn.execute(
                "SELECT e.event_id,e.status FROM events e JOIN ticket_inventory i ON i.event_id=e.event_id WHERE i.ticket_type_id=%s FOR SHARE OF e", (ticket_type_id,)
            ).fetchone()
            if not event:
                raise NotFound("Event or ticket type not found")
            if event["status"] != "PUBLISHED":
                raise Conflict("Event is not published")
            if event_id is not None and event["event_id"] != event_id:
                raise Conflict("Ticket type does not belong to event")
            existing = conn.execute("SELECT * FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()
            if existing:
                if existing["ticket_type_id"] != ticket_type_id or existing["quantity"] != quantity:
                    raise Conflict("Order already has a different hold")
                inventory = conn.execute("SELECT * FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ticket_type_id,)).fetchone()
                if event_id is not None and inventory["event_id"] != event_id:
                    raise Conflict("Ticket type does not belong to event")
                expired = conn.execute(
                    "UPDATE ticket_holds SET status='EXPIRED' WHERE hold_id=%s "
                    "AND status='ACTIVE' AND expires_at <= clock_timestamp() RETURNING *",
                    (existing["hold_id"],),
                ).fetchone()
                if expired:
                    return self._hold(expired)
                existing = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (existing["hold_id"],)).fetchone()
                return self._hold(existing)
            inventory = conn.execute(
                "SELECT * FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ticket_type_id,)
            ).fetchone()
            if not inventory:
                raise NotFound("Ticket type not found")
            if event_id is not None and inventory["event_id"] != event_id:
                raise Conflict("Ticket type does not belong to event")
            if inventory["price_minor"] is None or inventory["currency"] is None:
                raise Conflict("Ticket type has no configured price")
            # Expire only ACTIVE holds; payment-in-progress remains protected.
            conn.execute("UPDATE ticket_holds SET status='EXPIRED' WHERE ticket_type_id=%s AND status='ACTIVE' AND expires_at <= clock_timestamp()", (ticket_type_id,))
            used = conn.execute(
                "SELECT COALESCE(SUM(quantity),0) AS used FROM ticket_holds WHERE ticket_type_id=%s AND status IN ('ACTIVE','PAYMENT_IN_PROGRESS','SOLD')",
                (ticket_type_id,),
            ).fetchone()["used"]
            if used + quantity > inventory["capacity"]:
                raise CapacityUnavailable("Not enough capacity")
            row = conn.execute(
                """INSERT INTO ticket_holds (hold_id, order_id, ticket_type_id, quantity, status, expires_at, unit_price_minor, currency)
                   VALUES (%s,%s,%s,%s,'ACTIVE',clock_timestamp() + %s,%s,%s) RETURNING *""",
                (uuid4(), order_id, ticket_type_id, quantity, timedelta(seconds=self.hold_seconds), inventory["price_minor"], inventory["currency"]),
            ).fetchone()
            return self._hold(row)

    def begin_payment(self, hold_id: UUID) -> Hold:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            # Lock order matches expiry: inventory row, then hold row.
            ref = conn.execute("SELECT ticket_type_id FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            if not ref:
                raise NotFound("Hold not found")
            event = conn.execute(
                "SELECT e.status FROM events e JOIN ticket_inventory i ON i.event_id=e.event_id WHERE i.ticket_type_id=%s FOR SHARE OF e", (ref["ticket_type_id"],)
            ).fetchone()
            if not event or event["status"] != "PUBLISHED":
                raise Conflict("Event is not published")
            conn.execute("SELECT ticket_type_id FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ref["ticket_type_id"],))
            row = conn.execute(
                """UPDATE ticket_holds SET status='PAYMENT_IN_PROGRESS'
                   WHERE hold_id=%s AND status='ACTIVE' AND expires_at > clock_timestamp() RETURNING *""", (hold_id,)
            ).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
                if row["status"] != "PAYMENT_IN_PROGRESS":
                    raise Conflict("Hold is expired or cannot enter payment")
            return self._hold(row)

    def commit_hold(self, hold_id: UUID, payment: VerifiedPayment) -> Hold:
        """Commit only with a verified matching successful charge."""
        return self._transition(hold_id, "PAYMENT_IN_PROGRESS", "SOLD", payment)

    def release_hold(self, hold_id: UUID) -> Hold:
        """Release an unpaid active hold. Payment-in-progress requires reconciliation."""
        return self._transition(hold_id, "ACTIVE", "RELEASED")

    def release_declined(self, hold_id: UUID, payment: VerifiedPayment) -> Hold:
        return self._transition(hold_id, "PAYMENT_IN_PROGRESS", "RELEASED", payment)

    def release_refunded(self, hold_id: UUID, refund: VerifiedRefund) -> Hold:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            ref = conn.execute("SELECT ticket_type_id FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            if not ref:
                raise NotFound("Hold not found")
            conn.execute("SELECT ticket_type_id FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ref["ticket_type_id"],))
            hold = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            if refund.status != "SUCCEEDED" or hold["payment_charge_id"] != refund.charge_id:
                raise Conflict("Refund does not match the hold's payment")
            if hold["status"] == "RELEASED" and hold["refund_id"] == refund.refund_id:
                return self._hold(hold)
            if hold["status"] != "SOLD":
                raise Conflict("Only a sold hold can be released after refund")
            try:
                row = conn.execute("UPDATE ticket_holds SET status='RELEASED', refund_id=%s WHERE hold_id=%s RETURNING *", (refund.refund_id, hold_id)).fetchone()
            except psycopg.errors.UniqueViolation as exc:
                raise Conflict("Refund already used") from exc
            return self._hold(row)

    def _transition(self, hold_id: UUID, source: str, target: str, payment: VerifiedPayment | None = None) -> Hold:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            ref = conn.execute(
                "SELECT ticket_type_id FROM ticket_holds WHERE hold_id=%s", (hold_id,)
            ).fetchone()
            if not ref:
                raise NotFound("Hold not found")
            inventory = conn.execute(
                "SELECT * FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE",
                (ref["ticket_type_id"],),
            ).fetchone()
            if payment is not None and target == "RELEASED":
                hold = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
                if (payment.status != "DECLINED" or payment.order_id != hold["order_id"]
                    or hold["unit_price_minor"] is None or hold["currency"] is None
                    or payment.amount_minor != hold["unit_price_minor"] * hold["quantity"]
                    or payment.currency != hold["currency"]):
                    raise Conflict("Declined payment does not match the hold")
            if target == "SOLD":
                hold = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
                if (not payment or payment.status != "SUCCEEDED" or payment.order_id != hold["order_id"]
                    or hold["unit_price_minor"] is None or hold["currency"] is None
                    or payment.amount_minor != hold["unit_price_minor"] * hold["quantity"]
                    or payment.currency != hold["currency"]):
                    raise Conflict("Payment does not match the hold")
                if hold["status"] == "SOLD" and hold["payment_charge_id"] != payment.charge_id:
                    raise Conflict("Hold was committed using a different charge")
                try:
                    row = conn.execute(
                        "UPDATE ticket_holds SET status=%s, payment_charge_id=%s WHERE hold_id=%s AND status=%s RETURNING *",
                        (target, payment.charge_id, hold_id, source),
                    ).fetchone()
                except psycopg.errors.UniqueViolation as exc:
                    raise Conflict("Charge is already used for another hold") from exc
            else:
                row = conn.execute(
                    "UPDATE ticket_holds SET status=%s WHERE hold_id=%s AND status=%s RETURNING *",
                    (target, hold_id, source),
                ).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
                if row["status"] != target:
                    raise Conflict(f"Cannot transition {row['status']} to {target}")
            return self._hold(row)

    @staticmethod
    def _hold(row) -> Hold:
        return Hold(**{key: row[key] for key in ("hold_id", "order_id", "ticket_type_id", "quantity", "status", "expires_at", "unit_price_minor", "currency", "payment_charge_id")})
