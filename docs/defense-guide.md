# EventHub live defense guide

This guide rehearses the four demonstrations required by the brief. Use local disposable demo data, and do not reveal passwords, session tokens or ticket codes in shared screenshots. Payment and email are simulated. A successful local rehearsal is evidence for the exercised scenarios, not a production availability claim.

## Prepare

1. Start Docker Desktop. From the repository root, run `docker compose up -d --build` and wait for the databases and services to start. Existing database volumes must have the numbered migrations described in the README; Compose initialization scripts run automatically only on new volumes.
2. Open `http://127.0.0.1:8088/` and sign in with a prepared local organizer, attendee and administrator. Check that the event date is in the future and that tickets remain available. The optional `scripts/seed_demo_event.py` creates or resumes a marked demo event using an existing organizer account; see the README.
3. Open Jaeger at `http://127.0.0.1:16686` and keep the local project terminal available. The gateway and services must be healthy. Practice this walkthrough once before the defense.

## 1. Normal booking

- As organizer, create an event and submit it for approval. As administrator, approve it. As attendee, find it on Discover, choose one ticket and book it.
- Refresh My bookings until the order is confirmed; show the ticket. Show the confirmation under Messages, then show the event performance in the organizer view. The projection updates asynchronously.
- Explain that the saga requests a hold, reconciles or records a simulated payment, commits inventory and issues tickets before confirming. A ticket can be validated only once. Do not put its code in a shared screenshot.

## 2. Payment failure and recovery

Run the following from the repository root, after the local stack and test databases are prepared:

```powershell
.\services\orders\.venv\Scripts\python.exe scripts\payment_circuit_smoke.py
```

The script creates a separate temporary payment container, stops it to cause a real local connection failure, and starts it again. It checks that the circuit opens, the saga remains pending, and recovery completes with one charge. It removes its temporary container and test records. It does not stop the main payment service. Run this and other fault-injection scripts **one at a time**: some share the orders test database and can otherwise consume one another's queued work. For a separate fresh-volume concurrency rehearsal, `scripts/clean_start_smoke.py` starts two booking workers and sends two concurrent requests for the last seat; it checks for exactly one confirmed order.

Explain that a timeout does not mean a decline; payment lookup with a stable idempotency key is used to reconcile uncertainty. The circuit breaker is local to a worker process.

## 3. Booking trace through the function

From the repository root:

```powershell
$env:EVENTHUB_TRACE_SMOKE = '1'
.\services\orders\.venv\Scripts\python.exe scripts\notification_smoke.py
Remove-Item Env:EVENTHUB_TRACE_SMOKE
```

The scenario verifies that one trace contains the order API, booking worker, availability, payment, tickets, order outbox and notification function. It prints a local Jaeger link for the exact synthetic trace. Open that link, expand the spans, and explain how the persisted trace context travels through the saga and RabbitMQ message to the function. Jaeger's local storage is in memory and disappears when its container is recreated; spans can take a few seconds to appear.

The scenario uses synthetic users, an event and an order, then cleans them up. Its reminder check may take up to 75 seconds. It does not send real email. See `docs/distributed-tracing.md` for coverage limitations.

## 4. Rebuild the read model

As administrator, open **Administration** and click **Rebuild dashboard**. The operation replaces the local dashboard projection from retained source events. Before and after, show an organizer's event performance and compare the visible totals once the rebuild completes. Do not use this on a shared environment without coordinating: it changes the projection.

Explain that order, inventory and ticket events are the inputs; the read model is derived state and a rebuild must not create payments or issue tickets. The current replay loads retained events into memory, so it is intended for local-scale use. `scripts/dashboard_smoke.py` provides a disposable end-to-end verification and also replaces the local projection during its replay.

## Questions to be ready for

- Why does each service own its data, and why are some calls synchronous while others use RabbitMQ?
- How do the saga, idempotency and compensation handle a payment result that is uncertain?
- Why can the dashboard be rebuilt, and what are the limitations of the current replay?
- Which capabilities run locally and which AWS integrations were actually tested? What does the Lambda audit signal prove and not prove?
- Which application and domain decisions are independent of FastAPI and PostgreSQL, and which boundaries still need improvement?
- What do the two measured SLIs count, and why is a sample of three local bookings not representative of production?

See `docs/requirements-traceability.md`, `docs/architecture.md`, `docs/payment-compensation.md`, `docs/aws-integration.md` and `docs/observability-slos.md` for code references and limitations.
