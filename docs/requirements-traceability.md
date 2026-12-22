# EventHub requirements traceability

This matrix maps the default EventHub subject's functional requirements to the current local implementation and representative verification. A listed test demonstrates the cases it covers; it does not prove every possible distributed failure. Smoke scripts create disposable local data and may require running services and test databases. For commands and prerequisites, see the README.

| ID | Implementation | Representative verification and remaining qualification |
| --- | --- | --- |
| FR1 Accounts and access | `services/identity/app/application/accounts.py`, `services/identity/app/security.py`, and the web profile. | `services/identity/tests/` and `scripts/security_smoke.py` cover registration, login, roles, ownership and blocked sessions. Stronger production service identity and TLS remain open. |
| FR2 Event management | `services/availability/app/application/events.py` and `app/domain/events.py`; cancellation dispatcher in `app/event_cancellation_worker.py`. | `services/availability/tests/test_event_use_cases.py`, `test_events.py`, and `scripts/event_cancellation_smoke.py`; authorization and event-wide refund flows are exercised locally. |
| FR3 Search | `services/availability/app/application/events.py` and PostgreSQL event adapter. | `services/availability/tests/test_event_queries.py` and `test_events.py`; the discovery view provides keyword, city, category and date filters. |
| FR4 Reservation | `services/availability/app/application/reservations.py`, `app/domain/availability.py`, and `app/adapters/postgres_availability.py`. | `services/availability/tests/test_reservation_domain.py` and `test_availability.py` cover expiry and competing holds, including a last-seat race. These cases do not prove correctness for every infrastructure failure. |
| FR5 Payment | `services/payments/app/application/payments.py`, `services/orders/app/application/booking.py`, and `app/application/saga_runner.py`. | `services/payments/tests/test_payments.py`, `services/orders/tests/test_booking_worker.py`, and `scripts/payment_circuit_smoke.py` exercise simulated results, uncertainty and provider recovery. No real financial charge is made. |
| FR6 Tickets | `services/tickets/app/application/tickets.py`, `app/domain.py`, `app/repository.py`, and document-storage adapters. | `services/tickets/tests/test_tickets.py` and `scripts/saga_smoke.py` cover paid issuance, replay and download-related behavior. Codes are unique and are validated at check-in; the document itself does not establish current validity. |
| FR7 Cancellation and refunds | `services/orders/app/application/booking.py`, payment refund use cases, ticket cancellation and availability release. | `scripts/cancellation_smoke.py`, `scripts/refund_timeout_smoke.py`, and `scripts/event_cancellation_smoke.py` exercise attendee and organizer paths. The local policy has no event-time deadline and needs review before real deployment. |
| FR8 Notifications | `services/notifications/app/function.py`, `app/domain/message_planning.py`, reminder workers and the local simulated email provider. | `scripts/notification_smoke.py`, `scripts/simulated_email_smoke.py`, and notification tests cover message types, isolation and opt-out. Simulated email does not deliver to a real mailbox. |
| FR9 Dashboard | `services/dashboard/app/application/dashboard.py`, `app/domain.py`, `app/projection.py`, and consumer. | `services/dashboard/tests/test_projection.py` and `scripts/dashboard_smoke.py` cover projections and rebuild. Replay currently reads retained events into memory. |
| FR10 Moderation | Availability event use cases and identity account use cases. | `services/availability/tests/test_event_use_cases.py`, `services/identity/tests/`, and `scripts/security_smoke.py` cover role and access decisions. |
| FR11 Check-in | `services/tickets/app/application/tickets.py`, `app/domain.py`, and PostgreSQL repository. | `services/tickets/tests/test_tickets.py` and `scripts/saga_smoke.py` cover valid and repeated check-in; database tests include concurrent attempts. The demo screenshot records one successful check-in. |

## Technical requirements and evidence

- Orders and tickets store event streams and replay state; their tests include replay and unknown schema versions. Current streams use version 1 and no general upcaster is implemented.
- The booking saga persists state, retries uncertain operations and compensates selected confirmed failures; see `docs/payment-compensation.md` and `docs/payment-resilience.md`.
- RabbitMQ relays, outboxes and consumers connect order, inventory, ticket, dashboard and notification components; the event shapes are documented in `docs/event-catalog.md`.
- `docs/distributed-tracing.md` describes the booking-to-function trace; `docs/observability-slos.md` defines booking and payment indicators and reports the limited local sample.
- AWS S3, SNS, Lambda and DynamoDB were connected and tested as described in `docs/aws-integration.md`. The project counts S3 storage, SNS messaging and DynamoDB audit storage as three distinct non-core BaaS capabilities from one provider; the evaluator determines the final interpretation.
- `docs/twelve-factor.md`, `docs/migration-plan.md`, and `docs/architecture.md` explain choices and limitations. Port and adapter separation is still incomplete across all workers.

The checklist in `docs/requirements-checklist.md` is an ongoing work log. Its chronological entries describe earlier states and must not be interpreted as the latest status without reading later entries.
