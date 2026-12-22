# EventHub architecture and design rationale

This document describes the current development implementation and identifies gaps. It is not a claim of production readiness or of a completed migration from a real monolith. See the [event catalog](event-catalog.md), [migration plan](migration-plan.md), [booking protocol](reservation-payment-protocol.md), [tracing](distributed-tracing.md), and [SLO design](observability-slos.md).

## Service boundaries

```mermaid
flowchart LR
    U[Attendee / organizer / administrator] --> G[Nginx gateway and web app]
    G --> I[Identity]
    G --> A[Events and availability]
    G --> O[Orders API]
    G --> T[Tickets API]
    G --> D[Dashboard API]
    G --> N[Notifications API]
    O --> OD[(Orders DB)]
    A --> AD[(Availability DB)]
    I --> ID[(Identity DB)]
    T --> TD[(Tickets DB)]
    D --> DD[(Dashboard DB)]
    N --> ND[(Notifications DB)]
    W[Booking worker] --> OD
    W -->|hold / allocation| A
    W -->|charge / refund| P[Payment simulator]
    P --> PD[(Payments DB)]
    W -->|issue / cancel| T
    A -->|verify charge / refund| P
    T -->|verify hold and charge| A
    T -->|verify charge| P
    OD --> OR[Orders outbox relay]
    AD --> AR[Availability outbox relay]
    TD --> TR[Tickets outbox relay]
    OR --> B[RabbitMQ]
    AR --> B
    TR --> B
    B --> DC[Dashboard consumer]
    DC --> DD
    B --> NF[Notification event worker and function]
    NF --> N
    NF --> O
    NF --> A
    NF --> I
    N -. optional audit signal .-> SNS[AWS SNS]
    SNS -. event .-> L[AWS Lambda audit function]
    L -. event ID .-> DY[(AWS DynamoDB)]
    T -. optional ticket document .-> S3[(AWS S3)]
```

The identity, order, availability, payment simulator, ticket, dashboard and notification databases are separate local PostgreSQL databases/containers. Workers share their owning service's database, not another service's tables. The local payment simulator is a separate component that stands in for an external provider; it does not process real payments. The local email simulator records opted-in simulated deliveries; SES delivery and SES feedback are disabled and are not shown as a working cloud flow.

| Component | Responsibility and data ownership | Rationale / current limits |
| --- | --- | --- |
| Gateway and frontend | Fixed public service routes, static interface, internal-path filtering and local rate limits. | One entry point makes client routing consistent. The gateway forwards bearer tokens; services call identity and enforce their own authorization. Direct service ports are exposed on loopback for local development, and production TLS/proxy trust are not implemented. |
| Identity | Registration, local password hashes, sessions, profile, roles and blocking. | Separates identity from booking. It is self-hosted, not Cognito; production credential management and stronger service identity are open. |
| Availability/events | Events, ticket types, prices, capacity, holds and event-cancellation jobs. | Inventory belongs with reservation state so database locking can protect capacity. Event and hold records are state-based; their projection snapshots are published through an outbox. |
| Orders and booking worker | Event-sourced order streams, idempotent requests, durable saga state and retry scheduling. | Owns the cross-service booking/cancellation process without a distributed database transaction. Some post-payment or inconsistent outcomes still require operational investigation. |
| Payment simulator | Simulated charges/refunds and idempotent lookup. | Lets the saga demonstrate success, decline and uncertain timeout/reconciliation. Not a real payment provider. |
| Tickets | Event-sourced ticket streams, issuance index, unique codes and check-in. | Separates verification and one-time entry from order management; confirms hold and payment through service APIs before issuing. Optional S3 stores a private document, not authoritative ticket state. |
| Dashboard | Rebuildable read model for capacity, sales, revenue and ticket status. | Query traffic is isolated from booking writes and the view can be rebuilt from retained order, availability and sanitized ticket projection sources. The current rebuild is unpaginated. |
| Notifications | Local messages, reminders and an event-triggered local function; local email simulator and optional SNS/Lambda/DynamoDB audit signal. | Asynchronous handling avoids waiting for a notification on the booking request. The simulator is opt-in per user and local only; real SES email and its feedback worker are not enabled. |

## Communication choices

| Interaction | Mechanism | Reason and limitation |
| --- | --- | --- |
| Browser to APIs; service authentication and ownership checks | HTTP through the gateway; services consult identity and, where needed, the owner service. | Immediate authorization and responses. Current local service authentication uses a shared internal key; there is no production-grade service identity or TLS. |
| Booking worker to availability, payment simulator and tickets | Synchronous internal HTTP with a timeout, stable operation identifiers and durable saga retries. | Booking requires the result of a specific hold, charge or issuance step. A timeout is ambiguous and is reconciled rather than treated as a confirmed failure. The payment circuit breaker is per worker process, not cluster-wide. |
| Orders/availability/tickets to dashboard; orders to notification consumer | PostgreSQL transactional outbox, RabbitMQ durable exchange/queues and manual acknowledgement. | Projection and notifications can lag without blocking the request. Publisher/consumer crashes can cause redelivery; dashboard deduplicates messages, and notification operations use stable message keys. Ticket codes are excluded from projection events. See the event catalog for exact contracts and limits. |
| Dashboard rebuild | Administrator request to dashboard; internal HTTP reads retained source records from orders, availability and tickets. | Reconstructs a read model without reissuing external side effects. Current exports load all records rather than a bounded, checkpointed stream. |
| Ticket download to optional S3 | Authorized ticket service performs PUT then GET against a private bucket. | Demonstrates managed storage behind an adapter. The database remains the source of truth; bucket retention, availability, IAM and cost need operational management. |
| Notification audit to optional SNS and Lambda | Local transactional outbox publishes a minimal notification identifier to SNS; Lambda writes to DynamoDB with conditional deduplication. | Demonstrates a managed messaging/function boundary with no recipient or body in the signal. This audit is not proof of delivery; SES email remains disabled. |

## Booking and cancellation sequence

```mermaid
sequenceDiagram
    actor User as Attendee
    participant API as Orders API
    participant DB as Orders DB / saga
    participant W as Booking worker
    participant A as Availability
    participant P as Payment simulator
    participant T as Tickets
    participant B as RabbitMQ
    participant D as Dashboard / notifications
    User->>API: Create order + idempotency key
    API->>DB: Store OrderCreated and saga
    API-->>User: Order and status location
    W->>A: Hold capacity; begin payment
    W->>P: Lookup or charge with stable key
    W->>A: Commit allocation using verified charge
    W->>T: Issue tickets against verified hold / charge
    W->>DB: Append progress and OrderConfirmed
    DB-->>B: Outbox relay publishes committed events
    B-->>D: Update projection / invoke notification
```

If payment is declined, the saga releases the hold and cancels the order. If the charge times out, the outcome is unknown and lookup/retry uses the same idempotency key. Selected verified failures after payment start a compensation flow that fences issuance, cancels applicable tickets, refunds and releases capacity after refund verification. Attendee cancellation requires unused tickets; organizer-wide event cancellation follows the implemented forced cancellation/refund path. Details and unresolved failure paths are in [payment compensation](payment-compensation.md).

## Data and consistency choices

Order and ticket aggregates rebuild their state from versioned events; both currently accept schema version `1` and reject unsupported versions rather than upcasting. Availability, identity, notifications and the simulator use state-based tables because current operations need their latest mutable state, while database outboxes provide the particular change history needed by downstream projections. This is a design choice, not a general claim that all state-based histories are replayable.

The dashboard now also projects sanitized ticket events into per-event issued, checked-in and cancelled counts. These counts are eventually consistent and separate from order-based sales. The local smoke test exercises ticket issuance, check-in, event cancellation and replay; it does not establish production-scale performance.

The brief permits simulated email/SMS for FR8. The local email provider records owner-scoped simulated receipts for opted-in users without connecting to an email server. It is not real mailbox delivery; live SES remains disabled. Its queue tags simulated and SES jobs separately to prevent one worker consuming the other's jobs.

There is no cross-service ACID transaction. The saga, idempotency keys, validation against owning services, outboxes and compensation reduce inconsistency, but temporary intermediate states and unresolved failures remain possible. Dashboard data is eventually consistent. In particular, do not describe the local tests as a proof that every arbitrary distributed failure has been eliminated.

## Layers and remaining gaps

The booking saga separates stage decisions in `services/orders/app/application/booking.py` and orchestration in `app/application/saga_runner.py` from the HTTP, PostgreSQL and tracing adapters. `app/adapters/postgres_saga.py` owns the transaction and row lock; `app/booking_worker.py` assembles the adapters. Known failure transitions are classified in `app/domain/saga_failure.py`. Application tests use fake storage and services, while PostgreSQL tests cover transaction rollback and competing workers. The notification service also exposes owner-scoped inbox and preference use cases through a store port, and its administrator and pagination checks are framework-independent.

The local notification function delegates event orchestration to `services/notifications/app/application/event_handler.py`, which accepts a port with operations such as fetching an order, scheduling a reminder and sending a message. `app/adapters/event_services.py` maps those operations to internal HTTP endpoints, while `app/adapters/http_client.py` translates missing and unavailable services into application-level outcomes. The function entry point remains responsible for invocation and tracing. Application tests exercise decisions with fake services, while integration scenarios verify the broker-to-function path.

The dashboard's source-service reads are in `services/dashboard/app/adapters/http_sources.py`, behind the `ProjectionSources` port. The adapter maps unavailable or missing source data into application errors; the HTTP entry point translates them into responses. A failed source read aborts replay before the projection is replaced.

The order service has an explicit domain model and application/event-store interfaces, with PostgreSQL and HTTP adapters. Ticket workflows now have application-level ports for persistence, reservation verification and authorization facts, and can be tested without FastAPI, PostgreSQL or network access. The ticket domain decides issuance idempotency and fences, check-in and order-wide cancellation; the PostgreSQL adapter applies these decisions under transaction locks and persists the resulting events. The HTTP adapter translates authorization errors. The payment simulator now has application-level repository ports and framework-independent rules for matching idempotent charge retries, refund eligibility and refund retry matching. PostgreSQL retains the locks and uniqueness constraints for concurrent operations. Availability's paid-hold use cases depend on payment-verification and persistence ports. Its domain validates charge matching, compensation fences and refund-based release; the PostgreSQL adapter applies those rules while holding the inventory lock. Reservation creation, capacity checks, retry matching and payment-start retries also use domain rules and a repository port; expiration remains an atomic database-time update. Event editing, ticket-type changes, submission prerequisites and capacity reductions now have domain validation called by the PostgreSQL adapter under its existing locks. Event-manager ownership and organizer/administrator role checks now use framework-independent authorization functions; HTTP handlers translate access denials into responses. Event creation, visibility, editing, transitions and ticket-type management use framework-independent application workflows with a repository port. Event search and organizer/admin lists also use application workflows that validate pagination, date ranges and role-scoped access. The dashboard uses framework-independent application workflows and a projection port for event access and administrator-only rebuilds; the PostgreSQL adapter retains transactional replay. Its projection also contains framework-independent domain logic. Notification event/reminder planning, email-review, suppression and delivery-eligibility decisions are framework-independent domain rules; service adapters fetch authoritative facts, and PostgreSQL still owns locking, audit writes and persistence. Identity account workflows now use a repository port and framework-independent authorization rules; the existing database adapter still manages password verification, sessions and transactional blocking. However, several services currently combine HTTP, persistence and orchestration in modules without a complete domain/application/ports/adapters split. The assignment requires hexagonal organization in **each** service, so further restructuring and domain-only tests are still needed. Avoid claiming that this requirement is complete solely because some modules have domain functions.

The report must also provide measured non-functional results, four justified design patterns, a twelve-factor assessment, a migration plan, and a working live demonstration. [Migration plan](migration-plan.md) is a proposed extraction strategy; it has not been exercised against a real monolith.
