# Reservation and payment coordination

Status: proposed design, not implemented or tested. Review this protocol alongside booking-state-machines.md; it refines that draft. Further details and test results must be recorded before calling it validated.

## Invariants

1. For each ticket type, confirmed allocations plus capacity protected by active or payment-in-progress holds cannot exceed the capacity.
2. A hold cannot both expire and enter payment in progress. These transitions are serialized by the availability service in a local database transaction.
3. Payment is initiated only after the availability service confirms that the hold entered PAYMENT_IN_PROGRESS. An order whose hold has expired cannot start payment.
4. A payment timeout is UNKNOWN, not a decline. Protected capacity stays reserved until the outcome is resolved and the saga completes or compensates.
5. A ticket is issued only for a confirmed successful payment, and only once per intended ticket. Paid orders that cannot be fulfilled require tracked recovery and, when appropriate, a confirmed refund.
6. All cross-service operations use stable identifiers and idempotency keys; business actions and publish intent are recorded durably.

## Proposed protocol

1. The order service creates an order and requests a hold with order ID, ticket type, quantity and an idempotency key. Availability atomically checks capacity and creates an ACTIVE hold with a server-generated expiry. If unavailable, it rejects the hold; no charge is requested.
2. Before the deadline, the order service requests BEGIN_PAYMENT for the hold. Availability locks or conditionally updates the hold only if it is ACTIVE and not expired according to the database clock. It returns the persisted PAYMENT_IN_PROGRESS result. Repeated requests with the same key return that result.
3. An expiry worker may expire only an ACTIVE hold whose deadline has passed, using an atomic conditional update in the same availability database. Thus either expiry or BEGIN_PAYMENT wins. If expiry wins, no charge may be initiated. If BEGIN_PAYMENT wins, the expiry worker must not release that hold.
4. Once BEGIN_PAYMENT is confirmed, the saga persists the payment attempt and requests the simulated charge using a stable attempt ID and provider idempotency key. Crashes are handled through persisted saga state and retry/reconciliation; design a durable handoff so a crash between steps never leaves an invisible hold.
5. On confirmed success, the saga asks availability to commit the protected hold to SOLD, idempotently; it then requests ticket issuance. If a theoretically impossible or exceptional commit failure occurs, keep the order unresolved, recover or refund the charge; do not silently issue a ticket against unavailable capacity.
6. The ticket service records each ticket as events and confirms issuance. The order service records confirmation. Events update the organizer dashboard and trigger appropriate notification/function work.
7. On confirmed decline, the saga releases the hold and records the failure. On timeout, query the provider by the original attempt/reference; maintain the protected hold while outcome is unresolved. If the provider cannot establish an outcome, escalate to a visible unresolved state with an operational recovery procedure. A timeout alone cannot safely prove a charge did not occur.
8. If a confirmed charge cannot eventually lead to ticket issuance, issue and confirm a refund before concluding compensation and releasing the allocation according to the saga policy. Persist uncertain refund status and reconcile it too.

## Trade-off and boundaries

An extended provider outage can leave capacity protected and reduce availability. This is deliberate while a charge outcome is unknown. A production policy would define escalation, provider guarantees and manual intervention; an arbitrary timer cannot prove an unknown charge failed. No atomic transaction spans the database, provider and broker; temporary in-progress states are expected. Our goal is durable recovery or compensation, observable unresolved work, and terminal consistency—not a claim of instantaneous distributed atomicity.

The simulator must support stable charge and refund idempotency, status lookup, delayed responses and persisted outcomes across a simulated service restart. The precise API and user-visible pending state will be specified in contracts.

## Required tests

- Race expiry and BEGIN_PAYMENT many times: exactly one wins; no charge is made when expiry wins.
- Concurrent holds for the final capacity: total held/sold never exceeds capacity.
- Duplicate BEGIN_PAYMENT and charge requests: same result and no duplicate charge.
- Provider charges but response times out: reconcile success, protect capacity and issue tickets once.
- Provider declines or never processed request: reconcile the actual result and release only when safe.
- Crash after hold transition, after charge request, after successful charge, and after ticket issue: restart resumes without duplicate charge or ticket.
- Broker redelivery and out-of-order delivery: idempotent handling; no lost saga or inconsistent projection.
- Failed ticket issuance: successful retry or confirmed refund and release; unresolved refund remains visible.
- Rebuild order/ticket state and dashboard projection without causing new payment or notification side effects.

## Open design decisions

- Exact API and event schemas, event versioning, authorization, saga storage and retry/dead-letter implementation.
- Accepted policy for prolonged unknown payment/refund outcomes and administrator intervention.
- Cancellation rules, refunds after check-in, event-wide cancellation and whether partial cancellation is allowed.
- Final provider and function implementations, BaaS interpretation, deployment topology and SLO targets.
