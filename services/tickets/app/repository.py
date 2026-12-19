import secrets
from uuid import UUID, uuid4
import psycopg
from psycopg.types.json import Jsonb
from app.domain import Conflict, NotFound, Ticket, replay


class PostgresTickets:
    def __init__(self, url: str):
        self.url = url

    def issue(self, order_id: UUID, hold_id: UUID, charge_id: UUID, quantity: int) -> list[Ticket]:
        if quantity <= 0:
            raise ValueError("Quantity must be positive")
        with psycopg.connect(self.url) as conn:
            lock = int.from_bytes(order_id.bytes[:8], "big", signed=True)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock,))
            if conn.execute("SELECT 1 FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,)).fetchone():
                raise Conflict("Ticket issuance is blocked for this order")
            existing = conn.execute("SELECT hold_id,charge_id,quantity FROM ticket_issuances WHERE order_id=%s", (order_id,)).fetchone()
            if existing:
                if existing != (hold_id, charge_id, quantity):
                    raise Conflict("Order already issued with different reservation details")
                return self._list(conn, order_id)
            try:
                conn.execute("INSERT INTO ticket_issuances(order_id,hold_id,charge_id,quantity) VALUES (%s,%s,%s,%s)", (order_id, hold_id, charge_id, quantity))
            except psycopg.errors.UniqueViolation as exc:
                raise Conflict("Reservation or charge already used") from exc
            for _ in range(quantity):
                ticket_id, code = uuid4(), secrets.token_urlsafe(32)
                conn.execute("INSERT INTO ticket_index(ticket_id,order_id,code) VALUES (%s,%s,%s)", (ticket_id, order_id, code))
                data = {"ticket_id":str(ticket_id), "order_id":str(order_id), "hold_id":str(hold_id), "code":code}
                conn.execute("INSERT INTO ticket_events(event_id,ticket_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,1,'TicketIssued',1,%s)", (uuid4(), ticket_id, Jsonb(data)))
            return self._list(conn, order_id)

    def block_issuance(self, order_id: UUID, hold_id: UUID, charge_id: UUID) -> list[Ticket]:
        """Fence issuance and revoke unused tickets in the same transaction."""
        with psycopg.connect(self.url) as conn:
            lock = int.from_bytes(order_id.bytes[:8], "big", signed=True)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock,))
            blocked = conn.execute("SELECT hold_id,charge_id FROM ticket_issuance_blocks WHERE order_id=%s", (order_id,)).fetchone()
            existing = conn.execute("SELECT hold_id,charge_id FROM ticket_issuances WHERE order_id=%s", (order_id,)).fetchone()
            if (blocked and blocked != (hold_id, charge_id)) or (existing and existing != (hold_id, charge_id)):
                raise Conflict("Reservation or payment does not match ticket issuance")
            rows = conn.execute("SELECT ticket_id FROM ticket_index WHERE order_id=%s ORDER BY ticket_id FOR UPDATE", (order_id,)).fetchall()
            tickets = [self._replay(conn, row[0]) for row in rows]
            if any(ticket.status == "CHECKED_IN" for ticket in tickets):
                raise Conflict("Used tickets require manual review")
            conn.execute("INSERT INTO ticket_issuance_blocks(order_id,hold_id,charge_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (order_id,hold_id,charge_id))
            for ticket in tickets:
                if ticket.status == "ISSUED":
                    version = conn.execute("SELECT MAX(sequence_number) FROM ticket_events WHERE ticket_id=%s", (ticket.ticket_id,)).fetchone()[0]
                    conn.execute("INSERT INTO ticket_events(event_id,ticket_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,%s,'TicketCancelled',1,%s)", (uuid4(),ticket.ticket_id,version+1,Jsonb({"reason":"issuance_compensation"})))
            return self._list(conn, order_id)

    def get(self, ticket_id: UUID) -> Ticket:
        with psycopg.connect(self.url) as conn:
            return self._replay(conn, ticket_id)

    def get_by_code(self, code: str) -> Ticket:
        with psycopg.connect(self.url) as conn:
            row = conn.execute("SELECT ticket_id FROM ticket_index WHERE code=%s", (code,)).fetchone()
            if not row:
                raise NotFound("Ticket not found")
            return self._replay(conn, row[0])

    def list_for_order(self, order_id: UUID) -> list[Ticket]:
        with psycopg.connect(self.url) as conn:
            return self._list(conn, order_id)

    def check_in(self, code: str) -> Ticket:
        with psycopg.connect(self.url) as conn:
            row = conn.execute("SELECT ticket_id FROM ticket_index WHERE code=%s FOR UPDATE", (code,)).fetchone()
            if not row:
                raise NotFound("Ticket not found")
            ticket_id = row[0]
            ticket = self._replay(conn, ticket_id)
            if ticket.status != "ISSUED":
                raise Conflict("Ticket is not available for check-in")
            version = conn.execute("SELECT MAX(sequence_number) FROM ticket_events WHERE ticket_id=%s", (ticket_id,)).fetchone()[0]
            conn.execute("INSERT INTO ticket_events(event_id,ticket_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,%s,'TicketCheckedIn',1,%s)", (uuid4(), ticket_id, version + 1, Jsonb({})))
            return self._replay(conn, ticket_id)

    def cancel_order(self, order_id: UUID, force: bool = False) -> list[Ticket]:
        """Cancel all unused tickets atomically; serialize against check-in."""
        with psycopg.connect(self.url) as conn:
            rows = conn.execute(
                "SELECT ticket_id FROM ticket_index WHERE order_id=%s ORDER BY ticket_id FOR UPDATE", (order_id,)
            ).fetchall()
            if not rows:
                raise NotFound("Order has no tickets")
            tickets = [self._replay(conn, row[0]) for row in rows]
            if not force and any(ticket.status == "CHECKED_IN" for ticket in tickets):
                raise Conflict("An already-used ticket cannot be refunded")
            for ticket in tickets:
                if ticket.status == "ISSUED" or (force and ticket.status == "CHECKED_IN"):
                    version = conn.execute("SELECT MAX(sequence_number) FROM ticket_events WHERE ticket_id=%s", (ticket.ticket_id,)).fetchone()[0]
                    conn.execute(
                        "INSERT INTO ticket_events(event_id,ticket_id,sequence_number,event_type,schema_version,payload) VALUES (%s,%s,%s,'TicketCancelled',1,%s)",
                        (uuid4(), ticket.ticket_id, version + 1, Jsonb({"reason": "event_cancelled" if force else "attendee_cancellation"})),
                    )
            return self._list(conn, order_id)

    @staticmethod
    def _replay(conn, ticket_id: UUID) -> Ticket:
        rows = conn.execute("SELECT event_type,schema_version,payload FROM ticket_events WHERE ticket_id=%s ORDER BY sequence_number", (ticket_id,)).fetchall()
        if not rows:
            raise NotFound("Ticket not found")
        return replay(rows)

    def _list(self, conn, order_id: UUID) -> list[Ticket]:
        rows = conn.execute("SELECT ticket_id FROM ticket_index WHERE order_id=%s ORDER BY ticket_id", (order_id,)).fetchall()
        return [self._replay(conn, row[0]) for row in rows]
