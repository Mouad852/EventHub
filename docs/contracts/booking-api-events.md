# Booking API and event contracts — draft

**Historical proposal:** the implemented event format and current event list are documented in [the event catalog](../event-catalog.md). The HTTP status and envelope described below are not the current contract.

Status: proposed; not implemented. Final schemas will be versioned and reflected in OpenAPI and the event catalog. No client may submit an authoritative price, payment status, role or ownership claim.

## Create an order

`POST /orders`, authenticated attendee, `Idempotency-Key` header.

Request: `event_id` (UUID), `ticket_type_id` (UUID), `quantity` (positive integer). The server obtains price and currency from the event/availability owner and records a price snapshot as part of the hold/booking agreement. Define maximum quantity and price changes before implementing.

Response: `202 Accepted` with `order_id`, `status` and status URL; repeated requests with the same key and same request fingerprint return the same order. Same key with a different request is rejected. Errors include invalid request, unauthenticated/unauthorized user and idempotency conflict. Exact codes and shapes remain to be specified.

`GET /orders/{order_id}` returns status and authorized order details. Pending payment or reconciliation must be visible. Authorization limits access to the owner and appropriately authorized administrators/organizers.

## Internal availability operations

- Create hold: order ID, ticket type, quantity, idempotency key. Response includes hold ID, authoritative price/currency and expiration, or unavailable.
- Begin payment: hold ID and operation key. Atomic transition checks expiry with the database clock. Returns payment-in-progress or expired/rejected; repeated requests return the original transition result.
- Commit/release hold: hold ID and stable operation key; conditional on valid state. Idempotent; conflicting transitions return a clear error.

These operations require authenticated service identity; precise routes, transport and event contracts remain open.

## Payment provider simulator

- Charge: payment attempt ID, order ID, amount in minor units, currency and stable idempotency key.
- Lookup: retrieve the provider's durable result by payment reference or idempotency key.
- Refund and refund lookup: separate stable idempotency key and durable status.

Charge outcomes: succeeded, declined, unknown/pending. A timeout is an unknown outcome, not a provider-confirmed decline. Provide controlled success, decline, timeout-before-processing and timeout-after-charge scenarios for tests. Authoritative semantics and status codes must be specified with the implementation.

## Event envelope

Every integration event carries `event_id`, `event_type`, `schema_version`, `producer`, `aggregate_id`, `aggregate_version`, `occurred_at`, `correlation_id`, `causation_id`, `trace_context` and a versioned payload. Payloads must avoid unnecessary personal information; amount uses integer minor units plus currency. Event ID is the deduplication key; consumers must also consider aggregate ordering and replay.

Candidate events: OrderCreated, HoldCreated, HoldReleased, AllocationCommitted, PaymentSucceeded, PaymentDeclined, TicketIssued, OrderConfirmed, RefundSucceeded, OrderCancelled and EventCancelled. These names are not approved final message contracts. The order and ticket event stores, event versioning, transactional outbox, projection replay source, deduplication and side-effect suppression require concrete implementations.
