"""Durable event cancellation dispatcher for the local development system."""
import json
import logging
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row

LOG = logging.getLogger("event-cancellation-worker")


class CancellationUnavailable(Exception):
    pass


class HttpOrderCancellation:
    def __init__(self, base_url: str, timeout: float = 2):
        self.base_url, self.timeout = base_url.rstrip("/"), timeout

    def request(self, event_id, order_id) -> str:
        key = os.getenv("EVENTHUB_INTERNAL_KEY")
        if not key:
            raise CancellationUnavailable("Internal credential is not configured")
        request = Request(f"{self.base_url}/internal/events/{event_id}/orders/{order_id}/cancel",
                          data=b"{}", headers={"Content-Type": "application/json", "X-Internal-Key": key}, method="POST")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.load(response)["status"]
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError) as exc:
            raise CancellationUnavailable("Order service unavailable or rejected cancellation") from exc


class EventCancellationWorker:
    def __init__(self, database_url: str, orders: HttpOrderCancellation):
        self.database_url, self.orders = database_url, orders

    def run_once(self) -> bool:
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            job = conn.execute("""SELECT * FROM event_cancellation_jobs WHERE status='PENDING'
                AND next_attempt_at <= clock_timestamp() ORDER BY next_attempt_at FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if not job:
                return False
            rows = conn.execute("""SELECT DISTINCT h.order_id FROM ticket_holds h
                JOIN ticket_inventory i ON i.ticket_type_id=h.ticket_type_id WHERE i.event_id=%s""", (job["event_id"],)).fetchall()
            complete = True
            try:
                for row in rows:
                    if self.orders.request(job["event_id"], row["order_id"]) != "CANCELLED":
                        complete = False
            except CancellationUnavailable as exc:
                complete = False
                LOG.warning("Event cancellation will retry: %s", exc)
            if complete:
                conn.execute("UPDATE event_cancellation_jobs SET status='COMPLETED',last_error=NULL,updated_at=clock_timestamp() WHERE event_id=%s", (job["event_id"],))
            else:
                attempts = job["attempts"] + 1
                delay = min(60, 2 ** min(attempts, 6))
                conn.execute("""UPDATE event_cancellation_jobs SET attempts=%s,last_error=%s,
                    next_attempt_at=clock_timestamp() + make_interval(secs => %s),updated_at=clock_timestamp() WHERE event_id=%s""",
                    (attempts,"Awaiting order cancellations",delay,job["event_id"]))
            return True


def main():
    logging.basicConfig(level=logging.INFO)
    database, orders = os.getenv("AVAILABILITY_DATABASE_URL"), os.getenv("ORDER_SERVICE_URL")
    if not database or not orders:
        raise RuntimeError("AVAILABILITY_DATABASE_URL and ORDER_SERVICE_URL are required")
    worker = EventCancellationWorker(database, HttpOrderCancellation(orders))
    while True:
        try:
            if not worker.run_once():
                time.sleep(1)
        except Exception:
            LOG.exception("Unexpected cancellation worker error; transaction rolled back")
            time.sleep(2)


if __name__ == "__main__":
    main()
