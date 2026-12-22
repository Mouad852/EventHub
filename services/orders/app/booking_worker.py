"""Run the durable booking saga using PostgreSQL and HTTP adapters."""
import logging
import os
import time

from app.adapters.http_booking_services import HttpServices
from app.adapters.postgres_saga import PostgresSagaStore
from app.adapters.saga_tracing import OpenTelemetryStages
from app.application.booking import BookingServices, RemoteError
from app.application.saga_runner import SagaRunner
from app.logging_config import configure_logging
from app.tracing import configure

LOG = logging.getLogger("booking-worker")


class BookingWorker(SagaRunner):
    def __init__(self, database_url: str, services: BookingServices):
        self.database_url = database_url
        super().__init__(PostgresSagaStore(database_url), services, OpenTelemetryStages())


def main():
    configure_logging()
    configure("eventhub-booking-worker")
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
