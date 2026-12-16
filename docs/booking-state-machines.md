# Booking state machines — initial design

Status: proposed; to be refined into explicit contracts and validated against failure scenarios before implementation. The database transactions and durable saga must enforce these transitions; a diagram by itself provides no consistency guarantee.

## Order and saga

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> AWAITING_HOLD: request hold
    AWAITING_HOLD --> PAYMENT_PENDING: hold accepted
    AWAITING_HOLD --> REJECTED: hold refused
    PAYMENT_PENDING --> PAYMENT_UNKNOWN: timeout / uncertain outcome
    PAYMENT_UNKNOWN --> PAYMENT_PENDING: reconciliation continues
    PAYMENT_UNKNOWN --> ISSUANCE_PENDING: payment confirmed
    PAYMENT_UNKNOWN --> CANCELLATION_PENDING: payment confirmed declined
    PAYMENT_PENDING --> ISSUANCE_PENDING: payment confirmed
    PAYMENT_PENDING --> CANCELLATION_PENDING: payment declined
    ISSUANCE_PENDING --> CONFIRMED: tickets issued
    ISSUANCE_PENDING --> REFUND_PENDING: issuance cannot complete
    CONFIRMED --> REFUND_PENDING: eligible cancellation
    REFUND_PENDING --> CANCELLATION_PENDING: refund confirmed
    CANCELLATION_PENDING --> CANCELLED: hold or capacity released
```

- Persist each saga transition so work resumes after restart. An uncertain payment is reconciled using the original provider reference and idempotency key; no new charge is started simply because a response timed out.
- The diagram models a successful refund path, not every retry or exception. Refund outcomes can also be uncertain; persist and reconcile them before marking refunded. Exhausted retries lead to an explicit unresolved/manual-review state with visibility and recovery procedure, rather than falsely reporting success.
- Ticket issuance and compensation must be idempotent. When payment is successful but issuing tickets fails, retry safely and, if needed, refund and release capacity. Cross-service intermediate states exist; reconcile them to the required consistency outcome and document their duration and limitations.
- Attendee cancellation eligibility, partial quantities, event-wide cancellation, already-used tickets, refund failures and organizer policies require explicit rules. They are not yet settled.

## Hold and availability

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: atomic capacity check and hold
    ACTIVE --> PAYMENT_IN_PROGRESS: payment attempt registered
    ACTIVE --> EXPIRED: deadline passes, no payment in progress
    ACTIVE --> RELEASED: cancellation / decline
    PAYMENT_IN_PROGRESS --> SOLD: confirmed payment and commit
    PAYMENT_IN_PROGRESS --> RELEASED: confirmed decline / successful compensation
    SOLD --> RELEASED: eligible cancellation and refund
```

- Availability is authoritative for the capacity invariant. A database transaction with locking or equivalent concurrency control must ensure sold plus active held capacity never exceeds capacity.
- The expiration worker and initiation of payment must compete through atomic transitions. Once payment is in progress, expiry cannot simply free capacity; the payment result must be reconciled or compensated. This may temporarily reduce available inventory during an outage; record the trade-off and define an operational resolution policy.
- Transitions shown are a proposed coordination contract. Prove them against concurrent expiry, payment callbacks, duplicated messages and crashes. Do not rely on service-to-service timing alone.

## Payment attempt

```mermaid
stateDiagram-v2
    [*] --> REQUESTED
    REQUESTED --> SUCCEEDED: provider confirms charge
    REQUESTED --> DECLINED: provider confirms decline
    REQUESTED --> UNKNOWN: timeout / ambiguous response
    UNKNOWN --> SUCCEEDED: lookup confirms charge
    UNKNOWN --> DECLINED: lookup confirms decline
    UNKNOWN --> UNKNOWN: outcome still unknown
    SUCCEEDED --> REFUND_REQUESTED: eligible refund
    REFUND_REQUESTED --> REFUNDED: provider confirms refund
    REFUND_REQUESTED --> REFUND_UNKNOWN: ambiguous response
    REFUND_UNKNOWN --> REFUNDED: lookup confirms refund
```

- Charge and refund requests use stable, separate idempotency keys. Persist provider references, attempts and confirmed outcomes. Define provider semantics and how an unresolved state is escalated.
- A circuit breaker, bounded timeouts and backoff retries apply to appropriate transient failures. A declined charge is a business outcome, not an automatic retry.

## Ticket

```mermaid
stateDiagram-v2
    [*] --> ISSUED: confirmed payment and idempotent issue
    ISSUED --> CHECKED_IN: valid first scan
    ISSUED --> CANCELLED: authorized cancellation
```

- Each ticket has an event stream and a unique verifiable code. Issuance must be tied to a confirmed payment; replay must not generate a new code or perform external actions.
- Enforce one successful check-in with a transaction or expected stream version. A repeated or concurrent scan must return an appropriate rejection.
- The policy for refunds after check-in and cancellation of events containing checked-in tickets remains to be defined.

## Next design tasks

1. Detail the exact hold/payment race protocol and compensation for a confirmed payment where capacity cannot be committed.
2. Define event contracts and schema versions, aggregate versioning, outbox/inbox, replay and side-effect suppression.
3. Define event cancellation and refund policy, including batch progress and recovery.
4. Specify BaaS choices and a real event-triggered function approach after confirming instructor expectations; define measurable SLOs.
5. Review all state machines against the requirement checklist and turn invariants and failure paths into meaningful tests.
