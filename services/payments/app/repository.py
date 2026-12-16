from uuid import UUID, uuid4
import psycopg
from psycopg.rows import dict_row
from app.domain import Charge, Refund, PaymentConflict, PaymentNotFound


class PostgresPayments:
    def __init__(self, url: str):
        self.url = url

    def charge(self, order_id: UUID, amount_minor: int, currency: str, key: str, outcome: str) -> Charge:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute(
                """INSERT INTO charges (charge_id, idempotency_key, order_id, amount_minor, currency, status)
                   VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING *""",
                (uuid4(), key, order_id, amount_minor, currency, outcome),
            ).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM charges WHERE idempotency_key=%s", (key,)).fetchone()
                if (row["order_id"], row["amount_minor"], row["currency"]) != (order_id, amount_minor, currency):
                    raise PaymentConflict("Idempotency key used with different payment details")
                if conn.execute("SELECT 1 FROM refunds WHERE charge_id=%s", (row["charge_id"],)).fetchone():
                    row["status"] = "REFUNDED"
            return self._charge(row)

    def get(self, charge_id: UUID) -> Charge | None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("""SELECT c.*, CASE WHEN r.charge_id IS NOT NULL THEN 'REFUNDED'
                                  ELSE c.status END AS status FROM charges c
                                  LEFT JOIN refunds r ON r.charge_id=c.charge_id WHERE c.charge_id=%s""", (charge_id,)).fetchone()
        return self._charge(row) if row else None

    def by_key(self, key: str) -> Charge | None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("""SELECT c.*, CASE WHEN r.charge_id IS NOT NULL THEN 'REFUNDED'
                                  ELSE c.status END AS status FROM charges c
                                  LEFT JOIN refunds r ON r.charge_id=c.charge_id WHERE c.idempotency_key=%s""", (key,)).fetchone()
        return self._charge(row) if row else None

    def refund(self, charge_id: UUID, key: str) -> Refund:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            charge = conn.execute("SELECT * FROM charges WHERE charge_id=%s FOR UPDATE", (charge_id,)).fetchone()
            if charge is None:
                raise PaymentNotFound("Charge not found")
            if charge["status"] != "SUCCEEDED":
                raise PaymentConflict("Only successful charges can be refunded")
            inserted = conn.execute(
                """INSERT INTO refunds(refund_id,idempotency_key,charge_id,status)
                   VALUES (%s,%s,%s,'SUCCEEDED') ON CONFLICT DO NOTHING RETURNING *""",
                (uuid4(), key, charge_id),
            ).fetchone()
            if not inserted:
                inserted = conn.execute("SELECT * FROM refunds WHERE idempotency_key=%s", (key,)).fetchone()
                if not inserted or inserted["charge_id"] != charge_id:
                    raise PaymentConflict("Refund key or charge already used")
            return Refund(inserted["refund_id"], inserted["charge_id"], inserted["status"])

    def refund_by_key(self, key: str) -> Refund | None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM refunds WHERE idempotency_key=%s", (key,)).fetchone()
        return Refund(row["refund_id"], row["charge_id"], row["status"]) if row else None

    def get_refund(self, refund_id: UUID) -> Refund | None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM refunds WHERE refund_id=%s", (refund_id,)).fetchone()
        return Refund(row["refund_id"], row["charge_id"], row["status"]) if row else None

    @staticmethod
    def _charge(row):
        return Charge(**{k: row[k] for k in ("charge_id", "order_id", "amount_minor", "currency", "status")})
