# Event and message catalog

This catalog describes the implementation in this checkout. It distinguishes persistent domain events, RabbitMQ messages and the separate AWS SNS audit signal. JSON examples are illustrative; they do not contain real accounts or ticket codes. The older [booking contract draft](contracts/booking-api-events.md) is a design proposal, not the current wire format.

## RabbitMQ integration envelope

The order, availability and ticket outbox relays publish persistent JSON messages to the durable topic exchange `eventhub.events`, using routing keys `orders`, `availability` and `tickets`, respectively. The actual body contains these fields:

| Field | Meaning |
| --- | --- |
| `event_id` | Deduplication identifier: a UUID string for orders, `availability:<outbox numeric id>` for availability, or `tickets:<event UUID>` for tickets. |
| `source` | `orders`, `availability` or `tickets`. |
| `entity_id` | Order, ticket-type inventory, hold or ticket UUID, depending on source and type. |
| `revision` | Positive sequence number within that entity's stream or projection revisions. |
| `event_type` | Order or ticket event name, or `inventory`/`hold` for availability snapshots. |
| `schema_version` | Currently `1`. |
| `payload` | JSON object whose fields depend on the type. |

For example, an order creation event on RabbitMQ has the following shape:

```json
{
  "event_id": "11111111-1111-4111-8111-111111111111",
  "source": "orders",
  "entity_id": "22222222-2222-4222-8222-222222222222",
  "revision": 1,
  "event_type": "OrderCreated",
  "schema_version": 1,
  "payload": {
    "order_id": "22222222-2222-4222-8222-222222222222",
    "event_id": "33333333-3333-4333-8333-333333333333",
    "ticket_type_id": "44444444-4444-4444-8444-444444444444",
    "quantity": 2
  }
}
```

`OrderCreated` in the order event store also has `attendee_id`; the outbox removes it before publication. `event_id` in the envelope identifies the message, while `payload.event_id` identifies the event being booked. The outbox database has `occurred_at`, but the relays do **not** currently include it in the body. Explicit `correlation_id` and `causation_id` fields are also not implemented. The order relay propagates W3C `traceparent` as a broker header when available; the availability and ticket relays currently do not propagate it. See `services/orders/sql/004_order_outbox.sql`, `006_booking_trace_context.sql`, and the services' `app/outbox_relay.py` files.

The relays use publisher confirms and mark a row published after broker confirmation. A crash between confirmation and the database update can publish a duplicate. Consumers must tolerate at-least-once delivery and cannot assume global order. `dashboard.events` binds to `#`; `notification.events` binds to `orders`. Invalid messages go to `dashboard.dead` or `notification.dead`, while transient failures are requeued. These queues are local RabbitMQ resources, not a complete production dead-letter operations process.

## Order domain events and published messages

All currently stored order event versions are `1`. The order stream is authoritative for order state; `Order.replay` rejects unknown versions and invalid sequences. Order events are inserted into `order_events` and, through the database trigger, into `order_outbox` in the same database transaction. The following payloads are the current implementation; UUIDs and ID arrays are strings in JSON.

| Event | Payload in the published message | Meaning and consumers |
| --- | --- | --- |
| `OrderCreated` | `order_id`, `event_id`, `ticket_type_id`, `quantity` | Order accepted; dashboard records event and quantity. The stored domain event also has `attendee_id`, removed from the published payload. |
| `HoldAcquired` | `hold_id`, `unit_price_minor`, `currency` | Availability hold acquired; dashboard uses the price snapshot for revenue. |
| `PaymentStarted` | `hold_id` | Hold entered payment-in-progress. |
| `PaymentSucceeded`, `PaymentDeclined` | `charge_id` | Simulated provider result verified by the saga; a timeout alone is not a decline. |
| `TicketsIssued` | `ticket_ids` array | The saga verified the expected issued tickets. |
| `OrderConfirmed` | `{}` | Saga completed booking; dashboard counts the sale and notification function creates a confirmation and schedules a reminder. |
| `CancellationRequested` | `{}` for attendee cancellation; `reason` for event cancellation | Confirmed order enters cancellation. |
| `BookingCompensationStarted` | `reason` | Post-payment issuance or allocation failure enters compensation. |
| `TicketsCancelled` | `ticket_ids` array, possibly empty for a fenced issuance with no issued tickets | Ticket cancellation/issuance fencing verified by the saga. |
| `RefundSucceeded` | `refund_id` | Verified refund; dashboard removes refunded revenue. |
| `CancellationRejected` | `reason` | Attendee cancellation rejected, for example when a ticket was used. |
| `OrderCancelled` | `reason` | Order cancellation completed. Notification function sends a simulated cancellation message for the supported attendee, event and compensation reasons; payment decline and unavailable reservation do not generate that message. |
| `OrderRedacted` | `{}` | Outbox tombstone emitted when the first stored order event is deleted, with revision `2147483647`. Dashboard marks the order redacted; notification consumer removes local order messages. This is not an event replayed by the order aggregate. |

The orchestrator's allocation-commit step does not itself append a separate `AllocationCommitted` order event. See `services/orders/app/booking_worker.py`, `app/domain/order.py`, `app/adapters/postgres_orders.py`, and `services/dashboard/app/domain.py`.

## Availability projection messages

Availability stores current inventory and holds as state, not as event-sourced aggregates. Database triggers publish versioned state snapshots and deletion tombstones to `availability_outbox`. The `event_type` is the entity type rather than a business event name.

| Type | Payload | Dashboard use |
| --- | --- | --- |
| `inventory` | `ticket_type_id`, `event_id`, `capacity`; deletion uses `ticket_type_id`, `event_id`, `deleted: true` | Capacity per ticket type and event. |
| `hold` | `hold_id`, `ticket_type_id`, `quantity`, `status`, `expires_at`; deletion uses `hold_id`, `ticket_type_id`, `deleted: true` | Reserved or sold quantity. Active holds count until their expiry; payment-in-progress and sold holds count. |

The projection keeps the newest revision for an inventory or hold entity. Order and ticket events are stored by revision and projected only across the contiguous prefix; redaction tombstones take precedence. `projection_messages` stores each message ID and digest, treats identical redelivery as a duplicate and rejects the same ID with different contents. The administrator rebuild endpoint obtains retained projection source records from orders, availability and tickets, then replaces the read model in a transaction while holding a projection lock. Replay does not issue payments, tickets or notifications. See `services/availability/sql/008_availability_outbox.sql` and `services/dashboard/app/projection.py`.

## Ticket event stream

Tickets are event sourced locally in the ticket database. A transactional ticket outbox publishes sanitized events to RabbitMQ for the dashboard. The order saga also calls the ticket service over HTTP and publishes its own `TicketsIssued` or `TicketsCancelled` order event after verification; those are separate order-stream facts.

| Stored type | Version | Payload | Meaning |
| --- | --- | --- | --- |
| `TicketIssued` | 1 | `ticket_id`, `order_id`, `hold_id`, `code` | First event, containing the unique ticket code. The code is sensitive. |
| `TicketCheckedIn` | 1 | `{}` | Issued ticket was used. |
| `TicketCancelled` | 1 | `reason` | Ticket invalidated for attendee/event cancellation or issuance compensation. |

`services/tickets/app/domain.py` replays a stream and rejects unsupported versions or invalid transitions. The ticket event store contains the code, so it needs access control and retention treatment. No claim is made that the broker carries ticket codes.

The ticket outbox publishes `TicketIssued` with only `order_id`, and `TicketCheckedIn` / `TicketCancelled` with `{}`; the ticket ID is the envelope `entity_id`. It removes the ticket code, hold ID and cancellation reason from the broker payload. Deleting the first ticket event removes that ticket's prior outbox rows and writes a `TicketRedacted` tombstone at revision `2147483647` with `{}`. The dashboard removes prior ticket projection events and its order link on the tombstone, and ignores late older ticket events. Messages already in the broker and other systems still require their own retention controls.

The dashboard joins ticket projections to order projections to count current `ISSUED`, `CHECKED_IN` and `CANCELLED` statuses per event. These counts are separate from order-based sales and can temporarily differ due to eventual consistency or booking/compensation in progress. Its internal ticket replay export is protected by the shared service credential and is not exposed by the gateway. See `services/tickets/sql/003_ticket_outbox.sql`, `services/tickets/app/outbox_relay.py` and `services/dashboard/sql/002_ticket_projection.sql`.

## Function inputs and cloud audit signal

- `OrderConfirmed`, eligible `OrderCancelled`, and `OrderRedacted` reach the local notification function through RabbitMQ. The reminder worker separately invokes it with a local `ReminderDue` object containing `event_type` and `entity_id`; that is not a RabbitMQ integration event. The function reads current order, event and user information through internal HTTP APIs before creating its simulated in-app notification.
- When the optional SNS audit integration is enabled, the notification outbox publishes `{"schema_version":1,"event_type":"NotificationAvailable","event_id":"<notification UUID>"}` to its AWS topic. A Lambda records that identifier in DynamoDB; it does not deliver email. This payload has no recipient, subject or body. See [AWS integration](aws-integration.md).
- SES feedback processing and email delivery are implemented locally but disabled and not connected to a live SES feedback topic. Their future SNS/SQS messages are provider contracts, separate from the RabbitMQ envelope; see [email delivery](email-delivery.md).

## Contract limitations and validation

There is no schema registry, formal compatibility process or automatic upcaster; current replay rejects versions other than `1`. Source exports are currently unpaginated, so rebuilding very large histories needs a bounded, checkpointed design. Broker retries can duplicate delivery and consumers must remain idempotent. Data retention, dead-letter triage and production-safe redaction across all retained sources remain open.

Run the order, availability and dashboard service tests from their respective directories. With local services running, `scripts/dashboard_smoke.py` checks a sale, refund and replay; `scripts/outbox_recovery_smoke.py` exercises relay recovery. These are local test scenarios, not proof of production-scale performance.
