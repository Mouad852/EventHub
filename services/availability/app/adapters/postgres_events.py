from datetime import datetime
from uuid import UUID, uuid4
import psycopg
from psycopg.rows import dict_row
from app.domain.events import (
    Event,
    EventConflict,
    EventNotFound,
    next_status,
    validate_event_edit,
    validate_submission,
    validate_ticket_capacity,
    validate_ticket_type_change,
)



class PostgresEvents:
    def __init__(self, database_url: str):
        self.database_url = database_url

    @staticmethod
    def _event(row) -> Event:
        return Event(**{name: row[name] for name in ("event_id", "organizer_id", "title", "description", "venue", "city", "category", "starts_at", "status")})

    def create(self, organizer_id: UUID, title: str, description: str, venue: str, city: str, category: str, starts_at: datetime) -> Event:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            row = conn.execute("""INSERT INTO events(event_id,organizer_id,title,description,venue,city,category,starts_at,status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'DRAFT') RETURNING *""", (uuid4(),organizer_id,title,description,venue,city,category,starts_at)).fetchone()
            return self._event(row)

    def get(self, event_id: UUID) -> Event:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM events WHERE event_id=%s", (event_id,)).fetchone()
            if not row:
                raise EventNotFound("Event not found")
            return self._event(row)

    def list_managed(self, organizer_id: UUID | None, status: str | None, limit: int, offset: int) -> list[Event]:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            rows = conn.execute("""SELECT * FROM events WHERE (%s::uuid IS NULL OR organizer_id=%s)
                AND (%s::text IS NULL OR status=%s) ORDER BY created_at DESC,event_id DESC LIMIT %s OFFSET %s""",
                (organizer_id,organizer_id,status,status,limit,offset)).fetchall()
            return [self._event(row) for row in rows]

    def get_by_ticket_type(self, ticket_type_id: UUID) -> Event:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT e.* FROM events e JOIN ticket_inventory i ON i.event_id=e.event_id WHERE i.ticket_type_id=%s", (ticket_type_id,)).fetchone()
            if not row:
                raise EventNotFound("Event or ticket type not found")
            return self._event(row)

    def update(self, event_id: UUID, title: str, description: str, venue: str, city: str, category: str, starts_at: datetime) -> Event:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM events WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
            if not row:
                raise EventNotFound("Event not found")
            validate_event_edit(row["status"])
            row = conn.execute("""UPDATE events SET title=%s,description=%s,venue=%s,city=%s,category=%s,starts_at=%s,updated_at=clock_timestamp()
                WHERE event_id=%s RETURNING *""", (title,description,venue,city,category,starts_at,event_id)).fetchone()
            return self._event(row)

    def transition(self, event_id: UUID, action: str) -> Event:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM events WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
            if not row:
                raise EventNotFound("Event not found")
            if action == "cancel" and row["status"] == "CANCELLED":
                return self._event(row)
            status = next_status(row["status"], action)
            if action == "submit":
                count = conn.execute("SELECT count(*) AS n FROM ticket_inventory WHERE event_id=%s", (event_id,)).fetchone()["n"]
                validate_submission(count)
            row = conn.execute("UPDATE events SET status=%s,updated_at=clock_timestamp() WHERE event_id=%s RETURNING *", (status,event_id)).fetchone()
            if action == "cancel":
                conn.execute("INSERT INTO event_cancellation_jobs(event_id,status) VALUES (%s,'PENDING') ON CONFLICT (event_id) DO NOTHING", (event_id,))
            return self._event(row)

    def add_ticket_type(self, event_id: UUID, name: str, capacity: int, price_minor: int, currency: str) -> dict:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            event = conn.execute("SELECT * FROM events WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
            if not event:
                raise EventNotFound("Event not found")
            validate_ticket_type_change(event["status"], adding=True)
            return conn.execute("""INSERT INTO ticket_inventory(ticket_type_id,event_id,name,capacity,price_minor,currency)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING ticket_type_id,event_id,name,capacity,price_minor,currency""", (uuid4(),event_id,name,capacity,price_minor,currency)).fetchone()

    def list_ticket_types(self, event_id: UUID) -> list[dict]:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            if not conn.execute("SELECT 1 FROM events WHERE event_id=%s", (event_id,)).fetchone():
                raise EventNotFound("Event not found")
            return conn.execute("SELECT ticket_type_id,event_id,name,capacity,price_minor,currency FROM ticket_inventory WHERE event_id=%s ORDER BY name,ticket_type_id", (event_id,)).fetchall()

    def update_ticket_type(self, event_id: UUID, ticket_type_id: UUID, name: str, capacity: int, price_minor: int, currency: str) -> dict:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            event = conn.execute("SELECT * FROM events WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
            if not event:
                raise EventNotFound("Event not found")
            validate_ticket_type_change(event["status"], adding=False)
            item = conn.execute("SELECT * FROM ticket_inventory WHERE ticket_type_id=%s AND event_id=%s FOR UPDATE", (ticket_type_id,event_id)).fetchone()
            if not item:
                raise EventNotFound("Ticket type not found")
            conn.execute("UPDATE ticket_holds SET status='EXPIRED' WHERE ticket_type_id=%s AND status='ACTIVE' AND expires_at <= clock_timestamp()", (ticket_type_id,))
            used = conn.execute("SELECT COALESCE(SUM(quantity),0) AS n FROM ticket_holds WHERE ticket_type_id=%s AND status IN ('ACTIVE','PAYMENT_IN_PROGRESS','SOLD')", (ticket_type_id,)).fetchone()["n"]
            validate_ticket_capacity(capacity, used)
            return conn.execute("""UPDATE ticket_inventory SET name=%s,capacity=%s,price_minor=%s,currency=%s
                WHERE ticket_type_id=%s RETURNING ticket_type_id,event_id,name,capacity,price_minor,currency""", (name,capacity,price_minor,currency,ticket_type_id)).fetchone()

    def search(self, keyword: str | None, city: str | None, category: str | None, date_from: datetime | None, date_to: datetime | None, limit: int, offset: int) -> list[Event]:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            rows = conn.execute("""SELECT * FROM events WHERE status='PUBLISHED'
                AND (%s::text IS NULL OR title ILIKE ('%%' || %s || '%%') OR description ILIKE ('%%' || %s || '%%'))
                AND (%s::text IS NULL OR lower(city)=lower(%s))
                AND (%s::text IS NULL OR lower(category)=lower(%s))
                AND (%s::timestamptz IS NULL OR starts_at >= %s)
                AND (%s::timestamptz IS NULL OR starts_at < %s)
                ORDER BY starts_at,event_id LIMIT %s OFFSET %s""", (keyword,keyword,keyword,city,city,category,category,date_from,date_from,date_to,date_to,limit,offset)).fetchall()
            return [self._event(row) for row in rows]
