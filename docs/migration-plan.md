# Proposed migration from a monolith

The assignment asks how EventHub **would** be extracted from an existing monolith. No existing monolith, production data set or completed migration is present in this repository. This is a proposed application-level plan, not a claim that these steps have already occurred. Before using it on a real system, inventory its schemas, transaction boundaries, traffic, operational commitments and recovery requirements.

## Starting assumption and target

Assume an existing application owns accounts, events, inventory, orders, payment integration and ticket check-in in one database and exposes a single API. The target is the current EventHub service decomposition: identity, availability/events, orders and booking worker, payment simulator, tickets, dashboard and notifications, each with its own database where applicable. A gateway routes fixed public paths; RabbitMQ distributes selected committed changes. See [architecture](architecture.md) and [event catalog](event-catalog.md).

Use a strangler boundary at the gateway: move one capability or route at a time while remaining routes continue to use the monolith. Use branch by abstraction inside the monolith where a dependency such as payment or notification must be switched independently of the caller. These are migration choices, not patterns already applied to a real monolith here.

```mermaid
flowchart LR
    C[Clients] --> G[Gateway / routing boundary]
    G -->|not yet extracted| M[Legacy monolith]
    G -->|migrated routes| S[Extracted services]
    M --> L[(Legacy database)]
    S --> D[(Owned service databases)]
    M -. controlled change feed or outbox .-> B[Broker]
    S -. events .-> B
    B --> P[Rebuildable read model]
```

The change feed in this diagram is a proposed bridge. The existing application does not contain a monolith-side CDC implementation or a production traffic switch.

## Extraction order and justification

| Phase | Extract or introduce | Why this order | Exit evidence before routing production traffic |
| --- | --- | --- | --- |
| 0 | Instrument and stabilize the monolith; define IDs, API contracts and a baseline | Establish behavior and failure rates before changing ownership. Identify the existing owner of each write and the user-visible refund policy. | Representative baseline tests, trace/correlation plan, inventory and payment invariants, restore rehearsal, and agreed rollback authority. |
| 1 | Gateway and identity boundary | Give clients a stable entry point and establish role/ownership checks before exposing extracted routes. Branch the identity adapter so the old and new identity systems can be compared without trusting client roles. | Session and authorization compatibility; tested blocked-user behavior and a documented identity migration plan. Do not migrate password hashes blindly between incompatible systems. |
| 2 | Event catalog and search | Event details and search are read-heavy and can be shadowed before moving writes; extracting them demonstrates the boundary with less coupling to payment. | Compare filtered search and event ownership against legacy results; reconcile counts and route a limited cohort only after agreement. |
| 3 | Inventory and holds, including event cancellation | Capacity has a single authoritative writer and is the highest concurrency risk. Move its write boundary before order orchestration uses it. | Establish a cutover watermark; reconcile capacity, sold and active holds; prove concurrent requests do not oversell. Do not let the monolith and service independently allocate the same inventory. |
| 4 | Payment adapter and order booking saga | Introduce a provider port and stable idempotency/lookup before moving booking. Move orchestration only after inventory ownership is unambiguous. | Simulated success, decline, timeout-before/after charge, retry and compensation tests; reconcile in-flight payment attempts and outstanding holds before switching writes. |
| 5 | Ticket issuance and check-in | Tickets depend on verified payment and allocation. Move issuance and check-in only when the payment and order state contracts are stable. | Preserve existing ticket IDs and codes securely; compare validity and one-time check-in, including cancellations; test replay on imported streams. |
| 6 | Dashboard and notifications | These are downstream consumers. Build and compare projections in shadow mode and trigger notifications from committed changes. Keep notification side effects suppressed during replay. | Compare sales, capacity and revenue to authoritative records; rebuild the projection and verify no duplicate messages or external deliveries. |
| 7 | Retire remaining legacy paths | Remove the old capability only after reconciliation, observability and an agreed rollback window. | Traffic and data ownership checks, runbooks and signed-off evidence; decommissioning requires a separate decision. |

## Data migration and event sourcing

1. Identify stable legacy IDs and map ownership; migrate non-sensitive reference data before transactional data. Preserve IDs where possible and record any mappings securely. Protect exported ticket codes and personal data.
2. Take a consistent snapshot at a recorded position, then capture changes after that position using a reliable legacy outbox or CDC bridge. The bridge must carry stable IDs and be replayable. Avoid an uncoordinated dual write: a successful first write and failed second write can violate inventory or payment consistency.
3. Compare source and target counts and business invariants continuously. A proposed order/ticket import must construct an explicit, versioned baseline for records whose historical events are unavailable; it must not invent a detailed payment or ticket history. Prove replay of those baseline streams before enabling writes. The current order and ticket replay code does not yet provide a general legacy-baseline import, so this is outstanding implementation work.
4. Pause or fence affected legacy writes at cutover, drain or reconcile in-flight holds, charges and refunds, apply the final delta, and transfer single-writer authority. Use provider lookup with existing stable idempotency keys; never repeat an uncertain charge simply because a response was lost.
5. Rebuild the CQRS projection from the authoritative retained source, compare capacity, sales and revenue, then enable consumers and traffic. The existing local replay endpoint is a demonstration; production-scale snapshots, pagination and a consistent cross-service cutover watermark are still needed.

## Rollback and failure handling

Keep each phase independently reversible until its cutover is accepted. Before writes move, rollback can route reads to the legacy system. After a target starts accepting writes, routing back alone would discard those writes or create two owners; rollback needs a tested reverse replication/reconciliation plan and a write fence. After any external payment, reconcile its actual result before deciding whether to continue, compensate or reverse course. Preserve an audit trail and involve an operator for uncertain or inconsistent cases.

The current project demonstrates durable saga retries, payment lookup, ticket issuance fencing and selected compensations; it does not implement this full legacy migration or cross-system rollback. Production credentials, TLS, detailed operational alerts, large replay handling, and complete privacy/retention procedures remain open.

## Rehearsal and defense evidence

Use disposable local records for the working target: `scripts/gateway_smoke.py` exercises the main flow, `scripts/payment_circuit_smoke.py` demonstrates a payment failure and recovery, `scripts/dashboard_smoke.py` checks the read model before and after replay, and [distributed tracing](distributed-tracing.md) explains the booking trace. These demonstrate target behaviors; they do not demonstrate a legacy-data cutover. Record actual run dates and results in the final report rather than presenting target SLOs or unrun migration tests as measurements.
