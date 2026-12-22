from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from app.domain.availability import (
    CapacityUnavailable, Conflict, Hold, HoldState, NotFound, VerifiedPayment, VerifiedRefund,
    should_release_refunded, validate_begin_payment_retry, validate_capacity, validate_commit,
    validate_compensation, validate_declined_release, validate_event, validate_event_match,
    validate_hold_retry, validate_inventory, validate_quantity,
)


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
        validate_quantity(quantity)
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            # Lock by order first, then inventory, so retries cannot allocate twice.
            key = int.from_bytes(order_id.bytes[:8], "big", signed=True)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
            event = conn.execute(
                "SELECT e.event_id,e.status FROM events e JOIN ticket_inventory i ON i.event_id=e.event_id WHERE i.ticket_type_id=%s FOR SHARE OF e", (ticket_type_id,)
            ).fetchone()
            if not event:
                raise NotFound("Event or ticket type not found")
            validate_event(event["event_id"], event["status"], event_id)
            existing = conn.execute("SELECT * FROM ticket_holds WHERE order_id=%s", (order_id,)).fetchone()
            if existing:
                validate_hold_retry(self._hold(existing), ticket_type_id, quantity)
                inventory = conn.execute("SELECT * FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ticket_type_id,)).fetchone()
                validate_event_match(inventory["event_id"], event_id)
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
            validate_inventory(inventory["event_id"], event_id, inventory["price_minor"], inventory["currency"])
            # Expire only ACTIVE holds; payment-in-progress remains protected.
            conn.execute("UPDATE ticket_holds SET status='EXPIRED' WHERE ticket_type_id=%s AND status='ACTIVE' AND expires_at <= clock_timestamp()", (ticket_type_id,))
            used = conn.execute(
                "SELECT COALESCE(SUM(quantity),0) AS used FROM ticket_holds WHERE ticket_type_id=%s AND status IN ('ACTIVE','PAYMENT_IN_PROGRESS','SOLD')",
                (ticket_type_id,),
            ).fetchone()["used"]
            validate_capacity(inventory["capacity"], used, quantity)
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
                validate_begin_payment_retry(row["status"])
            return self._hold(row)

    def commit_hold(self, hold_id: UUID, payment: VerifiedPayment) -> Hold:
        """Commit only with a verified matching successful charge."""
        return self._transition(hold_id, "PAYMENT_IN_PROGRESS", "SOLD", payment)

    def release_hold(self, hold_id: UUID) -> Hold:
        """Release an unpaid active hold. Payment-in-progress requires reconciliation."""
        return self._transition(hold_id, "ACTIVE", "RELEASED")

    def release_declined(self, hold_id: UUID, payment: VerifiedPayment) -> Hold:
        return self._transition(hold_id, "PAYMENT_IN_PROGRESS", "RELEASED", payment)

    def prepare_compensation(self, hold_id: UUID, payment: VerifiedPayment) -> Hold:
        """Validate a charge and fence a late allocation commit before a refund."""
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            ref = conn.execute("SELECT ticket_type_id FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            if not ref:
                raise NotFound("Hold not found")
            conn.execute("SELECT ticket_type_id FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ref["ticket_type_id"],))
            hold = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            validate_compensation(self._hold_state(hold), payment)
            try:
                row = conn.execute("UPDATE ticket_holds SET payment_charge_id=%s, compensation_pending=TRUE WHERE hold_id=%s RETURNING *", (payment.charge_id,hold_id)).fetchone()
            except psycopg.errors.UniqueViolation as exc:
                raise Conflict("Charge is already used for another hold") from exc
            return self._hold(row)

    def release_refunded(self, hold_id: UUID, refund: VerifiedRefund) -> Hold:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            ref = conn.execute("SELECT ticket_type_id FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            if not ref:
                raise NotFound("Hold not found")
            conn.execute("SELECT ticket_type_id FROM ticket_inventory WHERE ticket_type_id=%s FOR UPDATE", (ref["ticket_type_id"],))
            hold = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
            if not should_release_refunded(self._hold_state(hold), refund):
                return self._hold(hold)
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
                validate_declined_release(self._hold_state(hold), payment)
            if target == "SOLD":
                hold = conn.execute("SELECT * FROM ticket_holds WHERE hold_id=%s", (hold_id,)).fetchone()
                validate_commit(self._hold_state(hold), payment)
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

    @classmethod
    def _hold_state(cls, row) -> HoldState:
        return HoldState(cls._hold(row), row["compensation_pending"], row["refund_id"])

    @staticmethod
    def _hold(row) -> Hold:
        return Hold(**{key: row[key] for key in ("hold_id", "order_id", "ticket_type_id", "quantity", "status", "expires_at", "unit_price_minor", "currency", "payment_charge_id")})
