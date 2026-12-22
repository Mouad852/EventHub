# EventHub

Cloud application development final project. The project is under development and does not yet satisfy the complete assignment. Local identity and access controls are enabled, but the setup is not production-ready.

## Start the development system

Install Docker Desktop and Docker Compose, start Docker, and create a local `.env` from `.env.example` with unique random credentials, including a separate metrics scrape token. Use URL-safe characters for the RabbitMQ password because it is embedded in an AMQP URL. This checkout already has a generated `.env`, which is ignored by Git. Then run from this folder:

```powershell
docker compose up -d --build
```

This starts the identity, order, event/availability, simulated payment, ticket, dashboard and notification services, their separate PostgreSQL databases, RabbitMQ, and their workers. It also starts a local-only email simulator; each user's email preference is off by default. The first start creates the administrator specified in `.env`; changing those values later does not reset an existing administrator. Development API documentation:

- EventHub web application: http://127.0.0.1:8088/
- API gateway: http://127.0.0.1:8088/health/live
- Orders: http://127.0.0.1:8000/docs
- Events and availability: http://127.0.0.1:8001/docs
- Simulated payment provider: http://127.0.0.1:8002/docs
- Tickets: http://127.0.0.1:8003/docs
- Identity: http://127.0.0.1:8004/docs
- Organizer dashboard: http://127.0.0.1:8005/docs
- Notifications: http://127.0.0.1:8006/docs
- Local Jaeger trace viewer: http://127.0.0.1:16686
- Local Prometheus metrics and alerts: http://127.0.0.1:9090

Credentials in `compose.yaml` are local development examples. The orders database binds to `127.0.0.1` by default; `EVENTHUB_ORDERS_DB_BIND` can override that address. This particular Windows checkout uses `0.0.0.0` because a WSL listener conflicts with the loopback binding on port 5432, so restrict network access with the host firewall until that conflict is resolved. PostgreSQL init scripts apply automatically only on a new volume. If upgrading an existing development database, apply the new numbered SQL scripts in order without deleting the volumes. In this development checkout, migrations through orders `007`, availability `009`, tickets `003`, dashboard `002`, and notifications `009` have been applied. The production-grade migration process remains to be implemented.

## Current behaviour

Events have draft, pending, published, suspended, removed and cancelled states. Organizers can create/edit their event details and ticket types; administrators approve, suspend or remove events. Search supports keyword, city, category and date range.

The booking worker persists a saga before coordinating a hold, a simulated payment, allocation and ticket issuance. Order and ticket state can be rebuilt from their event streams. Capacity changes and check-in use database locking; a payment timeout remains unresolved until the simulator can be queried with the same idempotency key.

If ticket issuance returns a confirmed conflict after payment and allocation, the saga blocks further issuance, cancels any unused tickets, obtains an idempotent full refund and releases capacity only after the refund is verified. Uncertain outcomes are retried; used or conflicting tickets block automatic compensation for operator investigation. The [compensation design](docs/payment-compensation.md) explains the failure classification, test and remaining gaps.

A confirmed allocation-commit conflict also enters compensation, but first verifies the charge and fences the hold against delayed commits. Timeouts remain pending and are retried; conflicting or unverifiable records cannot trigger a refund automatically.

Booking workers protect direct payment-provider calls with a process-local circuit breaker and preserve pending sagas during an outage. See [payment resilience](docs/payment-resilience.md) for the recovery behavior, test and limitations.

The organizer dashboard reads a separate, eventually consistent projection of order events and availability snapshots. Outbox records commit with their source changes, and relays publish them to RabbitMQ with publisher confirmation. The consumer deduplicates deliveries and handles out-of-order revisions. An administrator can rebuild the projection by replaying retained source events. Revenue is grouped by currency; `unpriced_orders` identifies older orders whose events did not capture a price. The current replay endpoint fetches all retained events into memory and is intended for this local-scale system.

For attendee cancellation, the provisional policy is a full refund if all tickets are unused. A durable process cancels tickets, refunds the verified charge and releases capacity. If a ticket has already been checked in, the cancellation is rejected. Organizer event cancellation stops new holds and starts a persistent dispatcher that requests cancellation of affected orders, including bookings in progress. Cancelled events use a full-refund policy even if a ticket was checked in. Both policies require review when event-time rules are implemented.

The identity service supports attendee and organizer registration, login, profile updates, logout, and administrator user blocking. Passwords are hashed with Argon2; session tokens expire and blocking revokes existing sessions. Orders and tickets check ownership, and worker-only endpoints require a separate shared credential. The local setup still needs TLS, stronger service identity, rate limiting and production secret management. The self-hosted identity service is not counted as a BaaS capability.

Notifications consume a separate durable RabbitMQ queue. A confirmation schedules a reminder for 24 hours before the event, or immediately for a future event less than 24 hours away; cancellation prevents pending reminders and creates a cancellation message. A reminder checks the current order and event before delivery and defers if the event has moved. In-app messages are visible to their owner at `GET /messages`; a local-only provider separately simulates email for opted-in users and exposes captured messages at `GET /simulated-emails`. No real email is sent by the simulator. Delivery is idempotent, deletion events remove message content, and a leased reminder is retried after worker failure. The first notification queue only receives newly published events: existing orders need an explicit, controlled backfill. Because services are asynchronous, cancellation and delivery can still race while the cancellation event is in transit.

Pending reminders are reconciled against the event service approximately every 30 seconds, including when an event moves earlier. A database lease allows recovery from worker failure, and a service outage leaves reminders pending for a later retry. The interval is a polling target rather than a delivery guarantee: backlogs, outages, or an event moved very close to its start can still delay or prevent a reminder. Event-change propagation and operational monitoring can reduce this delay.

The local event worker invokes a short-lived process for each function event. This demonstrates an event-triggered function boundary locally, but is not deployment to a managed FaaS platform and does not satisfy that deployment requirement by itself. The simulated provider also does not count as an external BaaS capability.

Ticket downloads use local generation by default; optional S3 storage has been verified against a private AWS bucket. An optional SNS worker has also been verified with an AWS Lambda and DynamoDB audit ledger. See the [AWS integration plan](docs/aws-integration.md) for startup, temporary credential expiry, security, costs and remaining BaaS/FaaS work. The audit integration does not send email.

An SES email delivery foundation is implemented but disabled and has not sent live email. See [email delivery](docs/email-delivery.md) for failure handling and prerequisites.

Opt in under Profile before booking; simulated deliveries then appear under Messages. The simulator does not contact an email provider and does not claim SES jobs. Existing database volumes require notification migration `009` before using the updated services. See [email delivery](docs/email-delivery.md) for mode separation and how to disable local simulation.

The order service exposes rolling booking and payment indicators to administrators at `GET /admin/slos`, and Prometheus-format gauges to authenticated internal clients at `GET /internal/metrics`. Local Prometheus collects these metrics and evaluates SLO and scrape-availability alert rules; definitions, targets and limitations are in [docs/observability-slos.md](docs/observability-slos.md). Local OpenTelemetry tracing connects new booking requests to the saga, service calls, RabbitMQ outbox and notification function; see [docs/distributed-tracing.md](docs/distributed-tracing.md). Production observability and alert delivery remain to be implemented.

The gateway writes JSON access records without request paths, query strings, authorization headers or client addresses. Verify this locally with `python scripts/gateway_logging_smoke.py`. To measure a disposable sample against the rolling indicators, run `python scripts/slo_evidence_smoke.py --count 10` with the orders virtual environment. The script waits until the 120-second booking window matures and removes its synthetic records; the measured sample is not a production load test.

The local [API gateway](docs/api-gateway.md) exposes fixed public service prefixes on port 8088, forwards bearer sessions and tracing, blocks internal routes and credentials at the edge, and rate-limits sign-in, registration and check-in. Individual service ports remain available locally for development and bypass those gateway limits.

The [web application](docs/web-application.md) provides attendee, organizer and administrator views for the main local workflows. Payment and notification delivery are simulated. Its real-browser visual and accessibility review remains outstanding.

Administrators can inspect repeatedly failing booking steps and request an audited retry from the [booking issues view](docs/saga-operations.md). Prometheus exposes a local alert when repeated failures persist.

## Prepare a demo event

With the local services running, create an organizer account through the web application. Then run the following command and enter that account's email and password when prompted:

```powershell
.\services\orders\.venv\Scripts\python.exe scripts\seed_demo_event.py
```

The helper creates a clearly marked sample event and uses the configured local administrator to approve it. It can resume a matching draft or reuse a published matching event when run by one operator. If the event was cancelled, suspended, removed or its date has passed, review it manually. The helper does not write the organizer's password to a file.

## Report draft

The working report is [docs/final-report-draft.md](docs/final-report-draft.md). Its INPT-template PDF is generated at `output/report-inpt/EventHub-report.pdf`. It records the latest local evidence and known gaps; review it against the actual submission revision and defense before treating it as final. To prepare its LaTeX source, install ReportLab in a Python environment and run `python scripts/build_template_report.py` from the repository root. Then run `tectonic EventHub-report.tex` from `output/report-inpt` (or compile with a compatible LaTeX distribution). The template and selected demo images are in `docs/report-template` and `docs/report-figures`.

The [requirements traceability matrix](docs/requirements-traceability.md) maps the functional requirements to code and representative verification. The [defense guide](docs/defense-guide.md) explains the local booking, failure, trace and replay demonstrations and their prerequisites. [Defense preparation notes](docs/defense-preparation.md) explain the design and its limitations.

For a disposable fresh-volume rehearsal alongside the existing local stack, run `python scripts/clean_start_smoke.py` with the orders virtual environment. It builds an isolated Compose project with an ephemeral gateway port, verifies the main flow and removes that project's containers, volumes and local build tags. The script uses the working-tree source snapshot, so repeat it for the final submission revision.

After generating the report, `python scripts/package_working_snapshot.py` creates a local review ZIP under `output/submission`. It excludes local `.env` files, AWS state, virtual environments and Git metadata; review the files before sharing. To rehearse a packaged snapshot, pass its path to `scripts/clean_start_smoke.py --archive`. A working ZIP is not a substitute for reviewing and publishing the required repository revision.

## Testing

With the Compose databases running, create or update isolated test databases without deleting existing data:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\init_test_databases.ps1
```

The order and availability test suites have local Python 3.12 virtual environments in their service folders. If setting up from scratch, run `py -3.12 -m venv .venv` and `.\.venv\Scripts\python -m pip install -e ".[test]"` from each service folder. Test URLs can be overridden with `ORDERS_TEST_DATABASE_URL`, `AVAILABILITY_TEST_DATABASE_URL`, `PAYMENTS_TEST_DATABASE_URL`, `TICKETS_TEST_DATABASE_URL`, `IDENTITY_TEST_DATABASE_URL`, `DASHBOARD_TEST_DATABASE_URL`, and `NOTIFICATIONS_TEST_DATABASE_URL`; they must point to isolated test databases. Each service's `tests` directory can be run from its service folder with `python -m pytest -q` in a suitable environment.

Development smoke scripts use disposable records and remove those records after the test. Run from the repository root using the orders virtual environment:

```powershell
.\services\orders\.venv\Scripts\python scripts\saga_smoke.py
.\services\orders\.venv\Scripts\python scripts\cancellation_smoke.py
.\services\orders\.venv\Scripts\python scripts\event_cancellation_smoke.py
.\services\orders\.venv\Scripts\python scripts\refund_timeout_smoke.py
.\services\orders\.venv\Scripts\python scripts\security_smoke.py
.\services\orders\.venv\Scripts\python scripts\dashboard_smoke.py
.\services\orders\.venv\Scripts\python scripts\notification_smoke.py
.\services\orders\.venv\Scripts\python scripts\simulated_email_smoke.py
.\services\orders\.venv\Scripts\python scripts\slo_smoke.py
.\services\orders\.venv\Scripts\python scripts\slo_evidence_smoke.py
.\services\orders\.venv\Scripts\python scripts\compensation_smoke.py
.\services\orders\.venv\Scripts\python scripts\allocation_compensation_smoke.py
.\services\orders\.venv\Scripts\python scripts\payment_circuit_smoke.py
.\services\orders\.venv\Scripts\python scripts\prometheus_smoke.py
.\services\orders\.venv\Scripts\python scripts\gateway_smoke.py
.\services\orders\.venv\Scripts\python scripts\saga_operations_smoke.py
.\services\orders\.venv\Scripts\python scripts\gateway_rate_limit_smoke.py
```

## Outstanding mandatory work

Production-grade security, notification backfill, real-browser interface validation, complete tracing and metrics operations, BaaS/FaaS integration, comprehensive migration and deployment documentation, recovery for other post-payment failures, and the final report and demonstration remain unfinished. Cross-service operations are eventually consistent; unresolved failures need operational recovery. The current simulated provider is not a real payment system.

Design documents and the full checklist are in `docs/`.

The [architecture](docs/architecture.md), [implemented event catalog](docs/event-catalog.md), [proposed monolith migration](docs/migration-plan.md), and [twelve-factor assessment](docs/twelve-factor.md) distinguish current behavior from planned work and known gaps.
