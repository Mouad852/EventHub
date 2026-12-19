import logging
import os
import time
from app.events_worker import invoke
from app.repository import NotificationRepository

def main():
    logging.basicConfig(level=logging.INFO)
    repo = NotificationRepository(os.environ["NOTIFICATIONS_DATABASE_URL"])
    while True:
        try:
            claim = repo.claim()
            if not claim:
                time.sleep(2)
                continue
            order_id, token = claim
            code, outcome = invoke({"event_type":"ReminderDue", "entity_id":str(order_id)})
            repo.finish(order_id, token, outcome if code == 0 else "retry")
        except Exception:
            logging.exception("Reminder dispatch failed; retrying")
            time.sleep(2)

if __name__ == "__main__":
    main()
