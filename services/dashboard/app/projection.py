import hashlib
import json
from uuid import UUID
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from app.domain import project_order

LOCK_KEY = 703821901


class DashboardProjection:
    def __init__(self, url: str):
        self.url = url

    def apply(self, message: dict) -> None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            self._apply(conn, message)

    def rebuild(self, fetch):
        # The lock also blocks consumers until the replacement commits. If fetch fails,
        # the transaction rolls back and the previous projection stays visible.
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            messages = fetch()
            for table in ("projection_messages","projection_order_events","projection_orders","projection_holds","projection_inventory"):
                conn.execute("DELETE FROM " + table)
            for message in messages:
                self._apply(conn, message)
            return len(messages)

    def _apply(self, conn, message: dict) -> None:
        required = {"event_id","source","entity_id","revision","event_type","schema_version","payload"}
        if not isinstance(message, dict) or not required.issubset(message):
            raise ValueError("Invalid event envelope")
        if message["schema_version"] != 1 or not isinstance(message["revision"], int) or isinstance(message["revision"], bool) or message["revision"] < 1:
            raise ValueError("Unsupported schema version or revision")
        entity = UUID(message["entity_id"])
        digest = hashlib.sha256(json.dumps(message, sort_keys=True, separators=(",",":"), ensure_ascii=False).encode()).hexdigest()
        added = conn.execute("INSERT INTO projection_messages(event_id,digest) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING event_id", (message["event_id"],digest)).fetchone()
        if not added:
            existing = conn.execute("SELECT digest FROM projection_messages WHERE event_id=%s", (message["event_id"],)).fetchone()
            if existing["digest"] != digest:
                raise ValueError("Event ID reused with different contents")
            return
        source, kind, payload = message["source"], message["event_type"], message["payload"]
        if not isinstance(payload, dict):
            raise ValueError("Invalid event payload")
        if source == "orders":
            conn.execute("INSERT INTO projection_order_events(order_id,revision,event_type,payload) VALUES (%s,%s,%s,%s)",
                         (entity,message["revision"],kind,Jsonb(payload)))
            rows = conn.execute("SELECT revision,event_type,payload FROM projection_order_events WHERE order_id=%s ORDER BY revision", (entity,)).fetchall()
            view = project_order([(r["revision"],r["event_type"],r["payload"]) for r in rows])
            conn.execute("""INSERT INTO projection_orders(order_id,event_id,quantity,unit_price_minor,currency,confirmed,refunded,cancelled,redacted,applied_revision)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(order_id) DO UPDATE SET
                event_id=EXCLUDED.event_id,quantity=EXCLUDED.quantity,unit_price_minor=EXCLUDED.unit_price_minor,currency=EXCLUDED.currency,
                confirmed=EXCLUDED.confirmed,refunded=EXCLUDED.refunded,cancelled=EXCLUDED.cancelled,redacted=EXCLUDED.redacted,applied_revision=EXCLUDED.applied_revision""",
                (entity,view.event_id,view.quantity,view.unit_price_minor,view.currency,view.confirmed,view.refunded,view.cancelled,view.redacted,view.applied_revision))
        elif source == "availability" and kind == "inventory":
            if UUID(payload["ticket_type_id"]) != entity:
                raise ValueError("Inventory identifier mismatch")
            conn.execute("""INSERT INTO projection_inventory(ticket_type_id,event_id,capacity,revision,deleted) VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT(ticket_type_id) DO UPDATE SET event_id=EXCLUDED.event_id,capacity=EXCLUDED.capacity,revision=EXCLUDED.revision,deleted=EXCLUDED.deleted
                WHERE projection_inventory.revision < EXCLUDED.revision""",
                (entity,UUID(payload["event_id"]),payload.get("capacity"),message["revision"],payload.get("deleted",False)))
        elif source == "availability" and kind == "hold":
            if UUID(payload["hold_id"]) != entity:
                raise ValueError("Hold identifier mismatch")
            conn.execute("""INSERT INTO projection_holds(hold_id,ticket_type_id,quantity,status,expires_at,revision,deleted) VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(hold_id) DO UPDATE SET ticket_type_id=EXCLUDED.ticket_type_id,quantity=EXCLUDED.quantity,status=EXCLUDED.status,
                expires_at=EXCLUDED.expires_at,revision=EXCLUDED.revision,deleted=EXCLUDED.deleted WHERE projection_holds.revision < EXCLUDED.revision""",
                (entity,UUID(payload["ticket_type_id"]),payload.get("quantity"),payload.get("status"),payload.get("expires_at"),message["revision"],payload.get("deleted",False)))
        else:
            raise ValueError("Unsupported event source or type")

    def get_event(self, event_id: UUID) -> dict:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            capacity = conn.execute("SELECT COALESCE(SUM(capacity),0) AS total FROM projection_inventory WHERE event_id=%s AND NOT deleted", (event_id,)).fetchone()["total"]
            used = conn.execute("""SELECT COALESCE(SUM(h.quantity),0) AS total FROM projection_holds h JOIN projection_inventory i ON i.ticket_type_id=h.ticket_type_id
                WHERE i.event_id=%s AND NOT i.deleted AND NOT h.deleted AND (h.status IN ('PAYMENT_IN_PROGRESS','SOLD') OR (h.status='ACTIVE' AND h.expires_at > clock_timestamp()))""", (event_id,)).fetchone()["total"]
            order_totals = conn.execute("""SELECT COALESCE(SUM(quantity),0) AS tickets_sold,
                COUNT(*) FILTER (WHERE unit_price_minor IS NULL OR currency IS NULL) AS unpriced_orders
                FROM projection_orders WHERE event_id=%s AND confirmed AND NOT refunded AND NOT cancelled AND NOT redacted""", (event_id,)).fetchone()
            revenue = conn.execute("""SELECT currency,SUM(quantity * unit_price_minor) AS amount_minor FROM projection_orders
                WHERE event_id=%s AND confirmed AND NOT refunded AND NOT cancelled AND NOT redacted AND unit_price_minor IS NOT NULL AND currency IS NOT NULL
                GROUP BY currency ORDER BY currency""", (event_id,)).fetchall()
        revenue = [{"currency":row["currency"], "amount_minor":int(row["amount_minor"])} for row in revenue]
        return {"event_id":str(event_id),"capacity":capacity,"reserved_or_sold":used,"remaining_capacity":capacity-used,
                "tickets_sold":order_totals["tickets_sold"],"unpriced_orders":order_totals["unpriced_orders"],"revenue_by_currency":revenue}
