"""Periodically recheck pending reminders without holding locks over HTTP."""
import logging
import os
import time
from datetime import datetime
from app.adapters.http_client import request
from app.application.event_handler import Missing, Retry
from app.repository import NotificationRepository

def reconcile_one(repo):
    claim = repo.claim_reconciliation()
    if not claim:
        return False
    order_id, event_id, token = claim
    starts_at = None
    try:
        event = request("AVAILABILITY", f"/internal/events/{event_id}")
        starts_at = datetime.fromisoformat(event["starts_at"].replace("Z", "+00:00"))
        if starts_at.tzinfo is None:
            raise ValueError("Event time must include a timezone")
    except (Missing, Retry, KeyError, ValueError, TypeError):
        # The event service may be temporarily unavailable; preserve the reminder.
        logging.warning("Reminder schedule could not be refreshed; it will be retried")
    repo.finish_reconciliation(order_id, token, starts_at)
    return True

def main():
    logging.basicConfig(level=logging.INFO)
    repo = NotificationRepository(os.environ["NOTIFICATIONS_DATABASE_URL"])
    while True:
        try:
            if not reconcile_one(repo):
                time.sleep(2)
        except Exception:
            logging.exception("Reminder reconciliation failed; lease will expire")
            time.sleep(2)

if __name__ == "__main__":
    main()
