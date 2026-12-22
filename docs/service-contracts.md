# EventHub — service responsibilities and contracts

**Historical proposal:** for the implementation currently in this checkout, see [architecture](architecture.md) and the [event catalog](event-catalog.md). Statements below about gateway authentication and the message envelope describe proposed choices, not necessarily implemented behavior.

Status: initial design proposal; not implemented or verified. Contracts below are conceptual, not final endpoint or message schemas. Each business service will use Python/FastAPI for its HTTP adapter, with application and domain layers independent of FastAPI.

## Actors and trust

Attendee, organizer and administrator authenticate through an identity capability. The gateway verifies identity and routes requests; each service enforces authorization for its own resources and operations. Service-to-service identity and the way trusted user context is conveyed remain to be designed. Client-provided role or price must not be trusted.

## Responsibilities and data ownership

| Component | Owns | Main responsibilities |
| --- | --- | --- |
| Identity capability | Identity and credentials, depending on chosen provider | Register, authenticate, maintain account/profile and support role and block status. Decide ownership of authorization roles and user-block state explicitly. |
| API gateway | Routing/configuration; no business data | Single entry point, token validation, request routing and trace propagation. |
| Event and availability service | Events, ticket types, prices, capacity, holds and allocation state | Organizer management, publishing/cancellation, event browsing/filtering, atomic capacity holds, release and allocation. Administrator event moderation is enforced here or through a separately specified authorization workflow. |
| Order service | Event-sourced order streams, saga state, payment attempts and refund workflow | Create orders, orchestrate hold/payment/ticket flow, handle cancellation/refund, recover pending work. |
| Ticket service | Event-sourced ticket streams and code/check-in records | Issue downloadable/verifiable tickets after payment, enforce one check-in, invalidate tickets when cancellation requires it. |
| Dashboard projection | Rebuildable read model and projection checkpoints | Consume events to compute organizer sales, remaining capacity and revenue. Ownership/deployment boundary remains open. |
| Notification function and provider | Function execution state is external; delivery tracking belongs to a designated durable component | Trigger confirmation, reminder and cancellation notifications; send via a chosen BaaS or simulated provider. Scheduler/trigger and delivery ownership remain open. |
| Payment provider simulator | Simulated provider's own charge/refund records | Support charge, status lookup and refund with stable idempotency semantics; simulate failures and preserve outcomes across restart. |

Each service owns its persistence and accesses another service through an agreed API or event, never through its tables. Search and admin-user management must be assigned concrete implementation and ownership before build. Database technology may be shared while ownership and access remain isolated.

## Initial HTTP operations

Paths and payloads are placeholders to refine in OpenAPI, including validation, error types, versioning, pagination and access rules.

- Identity: register, login, profile, role assignment and user-block operations. Authentication provider integration and permissions are open decisions.
- Events: create/update/publish/cancel an event; create/update ticket types; browse/filter by keyword, date, category and city; approve/suspend/remove an event. Restrict mutations by ownership and role.
- Availability (internal): create hold; begin payment for an active hold; commit hold; release hold; retrieve hold status. Stable request IDs and idempotency apply. The availability service calculates authoritative price and availability; the attendee cannot set them.
- Orders: create order; retrieve order and status; request cancellation; retrieve cancellation/refund status. Client idempotency key plus request fingerprint protects order creation.
- Tickets: list/download attendee's tickets; validate/check in a code for authorized organizer; issue/invalidate tickets through authenticated internal operations or messages. Ticket verification and access must prevent one organizer scanning another organizer's ticket without authority.
- Dashboard: retrieve event-level sales, capacity and revenue for an authorized organizer.
- Payment simulator (internal): submit charge, retrieve charge outcome, request refund, retrieve refund outcome; support idempotency and deterministic failure modes for tests.

Final decision on which internal operations are HTTP versus messages will be recorded per interaction, including timeout, retry and idempotency behavior. Both synchronous and asynchronous communication and a broker are mandatory.

## Initial message catalog

Events describe facts already committed by their owner. They are separate from commands requesting work. Names, schemas and consumer relationships are subject to design and versioning.

| Producer | Example event | Candidate consumers / purpose |
| --- | --- | --- |
| Event and availability | EventPublished, EventCancelled, HoldCreated, HoldReleased, AllocationCommitted | Search/dashboard updates; order cancellation workflow for event cancellation; capacity projection. |
| Order | OrderCreated, PaymentSucceeded, PaymentDeclined, OrderConfirmed, RefundSucceeded, OrderCancelled | Ticket workflow as needed, dashboard, notifications, audit. |
| Ticket | TicketIssued, TicketCheckedIn, TicketCancelled | Order workflow, dashboard where needed, notification/function. |

The order and ticket services persist events as their authoritative aggregate history; other services may use state-based data and must justify the choice. An integration event may be derived from a domain event, with an explicit contract and schema version. Event store, outbox, inbox/deduplication and replay mechanism must be designed so broker retention alone is not assumed to be a permanent event store.

Each event envelope should include event ID, type and schema version, producer, aggregate ID and aggregate version, timestamp, correlation ID, causation ID and trace context; payload contains only necessary information. Amounts use an explicit currency and exact decimal/minor-unit representation. Preserve compatible schema evolution or upcast older versions; test replays.

## Flow and reliability

1. Gateway forwards authenticated order request to order service.
2. Saga requests availability hold and atomically transitions it into payment-in-progress before a charge.
3. Payment adapter calls simulated provider with a stable idempotency key; unknown results are reconciled.
4. On confirmed payment, allocation is committed, and ticket issuance proceeds idempotently.
5. Events update projections and trigger notification/function work. Persist outgoing events using a transactional outbox where appropriate; consumers tolerate redelivery and define ordering, retry and dead-letter behavior.
6. For failures and compensation, use the detailed reservation-payment-protocol.md. Tickets and dashboard can be replayed without repeating external side effects.

Dashboard source events and calculations must explicitly handle holds, sales, cancellations and refunds. Projection can lag and must be rebuildable from a durable source, with an unambiguous checkpoint and replay strategy. Event-wide cancellation needs a durable batch/saga over affected orders, with progress, retries, refund reconciliation and idempotent ticket invalidation.

## Open decisions before implementation

- Confirm exact boundaries, event ordering, aggregate identities, ticket code verification and payment timeout/reconciliation semantics.
- Define refund policy, partial cancellations, hold duration, price changes, currency, event lifecycle and race handling.
- Select identity and two further BaaS capabilities; verify instructor's interpretation of local emulation and multiple capabilities per provider. Select a real event-triggered function runtime/trigger.
- Select gateway, database isolation, broker, tracing/metrics libraries and local orchestration; define SLI/SLO targets.
- Create concrete OpenAPI and versioned event schemas and derive tests. Validate all FR1–FR11 and all mandatory technical items against requirements-checklist.md.
