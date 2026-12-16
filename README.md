# EventHub

Cloud application development final project. The project is under development and does not yet satisfy the complete assignment. Local identity and access controls are enabled, but the setup is not production-ready.

## Start the development system

Install Docker Desktop and Docker Compose, start Docker, and create a local `.env` from `.env.example` with unique random credentials. This checkout already has a generated `.env`, which is ignored by Git. Then run from this folder:

```powershell
docker compose up -d --build
```

This starts the identity, order, event/availability, simulated payment and ticket services, their separate PostgreSQL databases, the booking worker and the event-cancellation worker. The first start creates the administrator specified in `.env`; changing those values later does not reset an existing administrator. Development API documentation:

- Orders: http://127.0.0.1:8000/docs
- Events and availability: http://127.0.0.1:8001/docs
- Simulated payment provider: http://127.0.0.1:8002/docs
- Tickets: http://127.0.0.1:8003/docs
- Identity: http://127.0.0.1:8004/docs

Credentials in `compose.yaml` are local development examples. PostgreSQL init scripts apply automatically only on a new volume. If upgrading an existing development database, apply the new numbered SQL scripts in order without deleting the volumes. In this development checkout, migrations through orders `003` and availability `007` have been applied. The production-grade migration process remains to be implemented.

## Current behaviour

Events have draft, pending, published, suspended, removed and cancelled states. Organizers can create/edit their event details and ticket types; administrators approve, suspend or remove events. Search supports keyword, city, category and date range.

The booking worker persists a saga before coordinating a hold, a simulated payment, allocation and ticket issuance. Order and ticket state can be rebuilt from their event streams. Capacity changes and check-in use database locking; a payment timeout remains unresolved until the simulator can be queried with the same idempotency key.

For attendee cancellation, the provisional policy is a full refund if all tickets are unused. A durable process cancels tickets, refunds the verified charge and releases capacity. If a ticket has already been checked in, the cancellation is rejected. Organizer event cancellation stops new holds and starts a persistent dispatcher that requests cancellation of affected orders, including bookings in progress. Cancelled events use a full-refund policy even if a ticket was checked in. Both policies require review when event-time rules are implemented.

The identity service supports attendee and organizer registration, login, profile updates, logout, and administrator user blocking. Passwords are hashed with Argon2; session tokens expire and blocking revokes existing sessions. Orders and tickets check ownership, and worker-only endpoints require a separate shared credential. The local setup still needs TLS, stronger service identity, rate limiting and production secret management. The self-hosted identity service is not counted as a BaaS capability.

## Testing

With the Compose databases running, create or update isolated test databases without deleting existing data:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\init_test_databases.ps1
```

The order and availability test suites have local Python 3.12 virtual environments in their service folders. If setting up from scratch, run `py -3.12 -m venv .venv` and `.\.venv\Scripts\python -m pip install -e ".[test]"` from each service folder. Test URLs can be overridden with `ORDERS_TEST_DATABASE_URL`, `AVAILABILITY_TEST_DATABASE_URL`, `PAYMENTS_TEST_DATABASE_URL`, `TICKETS_TEST_DATABASE_URL`, and `IDENTITY_TEST_DATABASE_URL`; they must point to isolated test databases. Each service's `tests` directory can be run from its service folder with `python -m pytest -q` in a suitable environment.

Development smoke scripts use disposable records and remove those records after the test. Run from the repository root using the orders virtual environment:

```powershell
.\services\orders\.venv\Scripts\python scripts\saga_smoke.py
.\services\orders\.venv\Scripts\python scripts\cancellation_smoke.py
.\services\orders\.venv\Scripts\python scripts\event_cancellation_smoke.py
.\services\orders\.venv\Scripts\python scripts\refund_timeout_smoke.py
.\services\orders\.venv\Scripts\python scripts\security_smoke.py
```

## Outstanding mandatory work

Production-grade security, notification and reminder flows, the event-derived organizer dashboard, messaging and a transactional outbox, tracing/metrics/SLOs, BaaS/FaaS choices, comprehensive migration and deployment documentation, post-payment failure compensation, and the final report and demonstration remain unfinished. Cross-service operations are eventually consistent; unresolved failures need operational recovery. The current simulated provider is not a real payment system.

Design documents and the full checklist are in `docs/`.
