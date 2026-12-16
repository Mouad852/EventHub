# EventHub — booking and payment design, version 0.1

Status: initial design proposal. Decisions marked open need validation before implementation. This design supports the full assignment and is not a claim that anything is implemented or tested.

## Goal and scope

An attendee reserves available tickets, pays through a simulated external provider and receives downloadable, verifiable tickets. The system must prevent overselling and recover from failures. Account management, event administration, search, cancellation, refunds, notifications, dashboard and check-in remain in scope as tracked in EventHub-requirements-checklist.md.

## Proposed boundaries

- Gateway: authenticated entry point; routing, authorization context and trace propagation. Choice of implementation remains open.
- Event and availability service: organizer event and ticket-type management; owns capacity, holds and their expiry. This service is the authority for availability.
- Order service: owns event-sourced orders and durable booking saga state; coordinates reservation, payment and ticket issuance, and cancellation/refund workflows.
- Payment provider simulator: external-system simulator with charge, status lookup and refund behavior. A payment adapter isolates its interface from the order domain. Whether payment integration merits its own business service remains open.
- Ticket service: owns event-sourced tickets, verifiable codes and one-time check-in.
- Dashboard projection: consumes business events to build a rebuildable organizer read model. Ownership and deployment boundary to be decided.
- Notification/function: an event-triggered, stateless, short-lived function processes an appropriate event. Runtime, trigger and actual notification integration remain open.
- Identity and BaaS: authenticate users and provide other non-core capabilities; concrete providers and local demo approach remain open.

Each business service has its own data store and accesses another service's data through a contract, not direct table access. PostgreSQL is the initial candidate; exact logical/physical isolation remains a design decision. RabbitMQ is a candidate for the broker. Python/FastAPI is the chosen working backend; FastAPI is an adapter around application and domain code, not a domain dependency.

## Booking flow — proposed

1. Attendee selects an event, ticket type and quantity. Gateway validates the identity and forwards the request with a correlation/trace context and client idempotency key.
2. Order service creates an order and durable saga with a unique order ID and records the request as an order event. Repeat requests with the same key return the original outcome, subject to a defined request fingerprint.
3. Saga requests a hold from availability. Availability atomically checks remaining capacity and records the hold with a deadline using its own database transaction. A unique request key makes repeats safe. An unavailable response closes the order without charging.
4. Once held, the saga requests a charge using an idempotency key derived from the order and payment attempt. Record payment attempt and provider reference durably. Simulated provider supports success, decline, delayed response and status lookup.
5. On confirmed payment, the order service records the result and requests ticket issuance. Ticket service issues exactly the intended tickets using a stable issuance key. Each ticket is recorded in its own event stream and has a unique verifiable code.
6. Order becomes confirmed after issuance is confirmed. Business events drive the dashboard and an event-triggered function. The attendee can download the issued tickets.

A synchronous response may be pending while the saga continues; the client can retrieve the order status. Exact API contracts, synchronous versus asynchronous interactions, and UI behavior are to be designed.

## Consistency and failure handling

- Capacity: enforce the invariant in the availability database with an atomic transaction, appropriate locking/constraints and a concurrency test. Distinguish available, held and sold capacity. Design how expiry races with payment/confirmation are resolved; do not blindly free a hold while payment has an unresolved outcome.
- Expired holds: a durable expiry process transitions eligible holds and emits the resulting event. Release is idempotent. Exact state machine and scheduler are open.
- Declined payment: record failure, release the hold idempotently and close the order. Retry only where appropriate; a business decline is not automatically a transient failure.
- Payment timeout: treat as unknown, not failed. Query the provider using the same payment reference/idempotency key; persist reconciliation work and recover after restarts. Do not issue a second charge or prematurely release capacity. Define a manual-review/compensation path for unresolved outcomes.
- Payment confirmed but issuance fails: persist a recoverable issuance task and retry idempotently. If issuance cannot ultimately succeed, trigger a tracked refund and release according to the saga's state machine. The assignment's 'no payment without ticket' is a target requiring a terminal recovery/compensation path; temporary in-progress states must be visible and measured, not represented as instantaneous atomicity across systems.
- Provider down: apply bounded timeout, retries with backoff for suitable transient operations and circuit breaker or fallback. Preserve pending state and inform the client.
- Notification down: retain/retry notification work without undoing a completed purchase; explain degraded behavior and its limits.
- Duplicate and out-of-order messages: use stable event IDs, consumer inbox/idempotency and version/order handling appropriate to each aggregate. Define retry/dead-letter and repair procedures.
- Database/message-broker gap: use a transactional outbox per publishing service where appropriate, so domain events and publish intent commit together; relay may redeliver and consumers must be idempotent.
- Check-in: use a conditional update or equivalent atomic invariant so concurrent scans cannot both succeed; record ticket lifecycle events.

## Event model — illustrative names, not final contracts

Order stream candidates: OrderCreated, TicketsHeld, PaymentRequested, PaymentOutcomeUnknown, PaymentSucceeded, PaymentDeclined, TicketIssuanceRequested, OrderConfirmed, OrderCancellationRequested, RefundSucceeded, OrderCancelled. Separate attempts, failure reasons and actor identity must be modeled where needed.

Ticket stream candidates: TicketIssued, TicketCheckedIn, TicketCancelled. Other business events include HoldCreated/HoldReleased and EventCancelled. Events need unique ID, event type and schema version, aggregate ID and version, occurrence time, correlation/causation IDs, and minimum necessary payload. Avoid unnecessary personal data.

Each event-sourced aggregate is reconstructed by replaying its stream. Use optimistic concurrency or equivalent expected-version checks on writes. Define version evolution/upcasting and replay compatibility with tests. The dashboard projection must be independently rebuildable without re-executing payment, sending notifications or causing other external side effects.

## Dashboard and measurements

Build sales, remaining capacity and revenue per event from suitable events. Define exact treatment of holds, failed orders, cancellations and refunds and make the projection idempotent. The read model may lag; measure and document this. Replay from a defined source and checkpoint strategy.

Define at least two SLIs and SLOs covering booking and payment, with explicit numerator/denominator or latency percentile, eligibility, window, instrumentation and measurement method. Values are targets to choose, not results. Propagate trace context through HTTP and message headers to the event-triggered function; expose health, metrics and structured logs.

## Architecture and testing

Each business service separates domain, application use cases, inbound/outbound ports and adapters. Dependencies point inward. Domain unit tests run without FastAPI, database or network. Use APIs and event contracts rather than shared persistence.

Required validation includes: unit tests for domain and policies; integration tests for database, outbox and broker boundaries; end-to-end or contract tests; contention tests for last seats and check-in; order and ticket stream replay including versioning; dashboard rebuild; provider decline, timeout, uncertain outcome and recovery; restart and duplicate-message scenarios; authorization and refund scenarios.

## Next decisions

1. Draw detailed state machines for holds, orders, payment attempts and tickets, including expiry/charge races and compensation.
2. Define interaction contracts, event payloads and ownership, including event ordering and reliable projection replay.
3. Confirm three BaaS capabilities and function runtime against instructor expectations; design local startup without assuming emulation alone qualifies.
4. Select gateway, Python libraries, database layout and tracing stack; record reasons.
5. Define refund policy, limits, SLOs and demonstrable tests; keep all functional requirements in scope.
