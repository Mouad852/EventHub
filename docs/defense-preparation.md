# EventHub defense preparation

These notes explain the implemented project in plain language. Use them alongside `docs/defense-guide.md` and the code; do not claim the local demonstrations prove production behavior.

## Why split EventHub into services?

Each service owns a specific responsibility and database: identity manages accounts and sessions; availability manages events, ticket types and holds; orders manages order events and the booking saga; payments simulates charges and refunds; tickets issues and checks tickets; dashboard maintains a read model; notifications handles messages and reminders. This keeps ownership explicit. It also introduces network failures, eventual consistency and operational overhead, so the system needs retries, reconciliation and observability.

## How is overselling prevented?

The availability service makes hold and capacity decisions under PostgreSQL transaction locks. The tests include a last-seat race. A separate local rehearsal ran two booking-worker replicas while two attendees requested the final seat: one order was confirmed and the other cancelled. These scenarios demonstrate the covered cases; they do not prove correctness under every possible failure or represent a load test.

## What happens during a booking?

The order service creates an order event and durable saga state. The worker obtains a timed hold, starts payment, obtains or reconciles the simulated charge, commits the allocation and requests tickets. It confirms the order only after it receives a valid set of issued tickets. The ticket service checks the reservation and charge before issuance.

The worker uses an application runner with storage, remote-service and tracing ports. PostgreSQL owns the saga transaction and row lock; HTTP and OpenTelemetry are adapters. The current worker keeps its saga transaction open during a remote call. This serializes a claimed step, but a slow dependency can hold the lock longer; timeouts and retry limit the immediate impact. A lease-based design could reduce long transactions, but would need careful fencing and recovery.

## What if payment times out?

A timeout is an uncertain result, not a decline. The worker keeps the saga pending and looks up the charge using the same idempotency key before attempting a new submission. A local failure scenario stopped a separate payment container, opened the circuit breaker, restarted it and verified that the booking resumed with one charge. The circuit breaker is process-local, not shared between replicas.

## What if something fails after payment?

For the confirmed allocation-commit and ticket-issuance conflict cases implemented here, the saga starts compensation. It fences delayed allocation or issuance, cancels unused tickets where appropriate, obtains an idempotent refund and releases capacity after refund verification. Uncertain results are retried. Some inconsistent or already-used states require operator review; the tests do not prove recovery from every distributed failure.

## Why use event sourcing and CQRS?

Orders and tickets store state changes as ordered events and reconstruct their current state by replay. The stored schema version is checked; the current code accepts version 1 and rejects unsupported versions. There is no general upcaster yet. The dashboard consumes order, inventory and sanitized ticket events into a read model for sales, revenue, capacity and ticket states. An administrator can rebuild that projection from retained events. The current rebuild loads retained events into memory and is intended for local-scale data.

## Why use a broker and an outbox?

Booking needs responses from availability, payments and tickets to decide the next saga step, so those interactions use synchronous HTTP with timeouts. The dashboard and notifications can update later, so source changes are written to an outbox and published through RabbitMQ. A publisher can crash after publishing but before recording success; consumers must tolerate duplicates. Ticket codes are excluded from dashboard messages.

## What do the AWS services do?

S3 stores and retrieves a private ticket document; the ticket event stream remains the source of truth for ticket validity. SNS carries a minimal notification audit signal. Lambda validates that signal and writes a small audit record to DynamoDB using a conditional write to limit duplicates within the retention window. These are three distinct managed backend capabilities from AWS. The signal is not proof that an email was delivered. Local simulated emails are opt-in and do not contact a mailbox; SES remains disabled.

Lambda is appropriate for the audit signal because the work is short-lived, stateless between invocations and triggered by an event. Durable state belongs in DynamoDB, not in the function process. The existing S3 and SNS/Lambda/DynamoDB paths were tested with synthetic data; cloud requests can incur charges and temporary credentials expire.

## What is traced and measured?

OpenTelemetry context is preserved from a new order through the saga, service calls, the order outbox and RabbitMQ to the notification function. Jaeger can display a synthetic trace. Prometheus scrapes booking and payment indicators. Gateway access logs and the booking worker use structured JSON, but logging and tracing are not complete for every path.

The proposed booking target is at least 99% confirmed within 120 seconds. The payment target is at least 99.5% resolved within 30 seconds; a recorded decline counts as resolved. On 20 December 2026, ten synthetic local bookings were 10/10 for each deadline; the entire rolling cohort was 12/12 for each. This is a small local sample, not evidence of production SLO compliance.

## What are the main limitations?

- Some service and worker boundaries remain coupled even though domain and application import checks pass.
- Replay is unbounded, and live event traffic can complicate a production rebuild.
- Service ports can bypass the local gateway. The orders database defaults to loopback, but this checkout uses an all-interface override due to a WSL port conflict.
- Real email delivery, production TLS, production secret handling and representative load testing are not demonstrated.
- The repository revision and live defense must be reviewed together before submission.

## What should be shown live?

Demonstrate a normal booking, a payment failure and recovery, a booking trace reaching the notification function, and a dashboard rebuild. The commands and precautions are in `docs/defense-guide.md`. Use only synthetic data and do not show passwords, access tokens or ticket codes in shared screenshots.
