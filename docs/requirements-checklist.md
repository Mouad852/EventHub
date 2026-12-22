# EventHub — requirements and verification checklist

Source: Final Project Description.pdf, sections 1–8. A checked functional or design item means an implementation and representative local evidence exist; it is not a proof against every failure or a sign that the final submission and defense are complete. Unchecked items still have implementation, verification, or delivery work outstanding. Older evidence entries below are a chronological history and later entries supersede earlier limitations. See [requirements traceability](requirements-traceability.md) for current code and test references.

## Project and delivery

- [ ] Individual project, submitted before the last course session (calendar date to confirm).
- [ ] Working application, source repository, PDF report, and mandatory live defense.
- [ ] Justify important choices, identify code locations and discuss limitations.
- [ ] Keep infrastructure work within application-level scope: no real cloud provisioning, Kubernetes, IaC or deployment pipelines required; local Compose is allowed.

## Functional requirements

- [x] FR1: Registration, login, attendee/organizer/administrator roles and profile. Verify authentication and role authorization.
- [x] FR2: Organizer creates, edits, publishes and cancels events with venue, date, category, ticket types, prices and capacity. Verify permissions and state changes.
- [x] FR3: Browse and search by keyword, date, category and city. Verify each filter and combinations.
- [x] FR4: Select tickets and hold them for a limited time. Verify expiry, release and competing last-seat requests; arbitrary distributed failures are not exhaustively proven.
- [x] FR5: Simulated external payment: success, failure and timeout. Verify all outcomes and recovery from uncertain payment results.
- [x] FR6: Issue downloadable tickets after payment with unique verifiable codes. Verify validity and payment linkage.
- [x] FR7: Attendee cancellation according to a refund policy; organizer event cancellation triggers refunds for affected orders. Verify eligibility and selected multi-order scenarios.
- [x] FR8: Confirmation, reminder and cancellation notifications; email/SMS provider may be simulated. Verify triggers and failure handling.
- [x] FR9: Organizer dashboard displays sales, remaining capacity and revenue per event from a CQRS read model. Verify values and replay.
- [x] FR10: Administrator approves, suspends or removes events and blocks users. Verify permissions and effects.
- [x] FR11: Validate ticket codes and prevent reuse. Verify valid, invalid and repeated check-ins, including concurrent attempts.

## Non-functional requirements

Define a measurable target, measurement method, design decision and result for each quality:

- [ ] Consistency: no double booking, no payment without ticket and no ticket without payment, including failures; define recovery and verification.
- [ ] Resilience: degraded operation when payment, notification or a service is unavailable.
- [ ] Scalability: stateless service instances; identify and treat search and reservation hot paths.
- [ ] Security: authentication, role-based authorization, input validation, secrets and personal data protection.
- [ ] Observability: structured logs, distributed traces, health endpoints, metrics and booking/payment SLOs.
- [ ] Maintainability: clear boundaries, framework-independent domain and automated tests.
- [ ] Evolvability: add payment provider, notification channel or pricing rule without changing domain core.
- [ ] Portability: same code across environments using configuration.

## Mandatory technical design and evidence

- [x] Explain cloud-native characteristics and how components map to cloud, BaaS and FaaS models.
- [x] Several business-capability services, each with clear responsibility and owned data; architecture diagram and database per service.
- [x] Synchronous and asynchronous communication through a broker, plus gateway or equivalent; justify interactions and provide diagrams.
- [x] Event-source both orders and tickets; persist sequences, replay state and reject unsupported event versions. There is no general upcaster yet; state-based storage elsewhere is explained.
- [x] Build at least one event-derived CQRS read model and demonstrate rebuilding it by replay.
- [x] Explicit booking/payment saga with coordination, failures and compensations; sequence diagrams and event catalog.
- [x] Consider transactional outbox and idempotent consumers and justify their use or absence.
- [x] Demonstrate timeouts, retry with backoff, and circuit breaker or fallback against a real failure scenario.
- [x] Distributed tracing with OpenTelemetry or equivalent from entry point across services and broker to function; expose metrics and health endpoints.
- [x] At least two SLIs with SLOs covering booking and payment; define measurements and report actual results. The measured sample is only three synthetic bookings.
- [x] Describe migration from an existing monolith, extraction order and reasons; link plan to relevant code. This is a proposal, not a completed migration.
- [x] Implement and verify three distinct AWS BaaS capabilities for non-core use: S3 ticket storage, SNS audit messaging and DynamoDB audit storage. The brief does not explicitly require different vendors; final interpretation belongs to the evaluator. Real email is not claimed; see [AWS integration plan](aws-integration.md).
- [x] Implement at least one event-triggered, stateless, short-lived function; justify function versus service.
- [ ] Apply hexagonal architecture in each service: domain, use cases, ports and adapters; test domain without framework, database or network.
- [x] Address all twelve factors or explain non-applicability in a report table and code, including known gaps.
- [x] Use at least four justified design patterns, with code references.
- [x] Automated unit and integration tests and contract or end-to-end tests for main flow; API documentation and one-command local startup. Repeat on the final submission revision.

## Repository deliverables

- [ ] All service, function and shared-component source code.
- [ ] README: install, configure, run and test; one-command local start.
- [ ] Example configuration, such as .env.example, without committed secrets.
- [ ] API documentation, event catalog and message contracts.
- [ ] Automated tests and instructions, including concurrency and event replay.
- [ ] Seed/sample data and a script demonstrating main scenarios.
- [ ] docs folder with diagrams, decision records, tracing/metrics setup and SLO definitions.

## PDF report

- [ ] Context and problem: business context, actors, cloud-native rationale, objectives, scope.
- [ ] Requirements: functional and measurable non-functional requirements, constraints, assumptions and priorities.
- [ ] Solution design: architecture, responsibilities, communication, event model, CQRS, saga, hexagonal structure, patterns, twelve factors, BaaS/FaaS, security, resilience, observability, SLOs and migration; justify choices.
- [ ] Implementation: justified stack, code organization, difficult details and requirement-to-code traceability.
- [ ] Validation: test strategy/results, consistency, failure scenarios, event replay and measured SLIs against SLOs.
- [ ] Critical discussion: trade-offs, rejected alternatives, limitations and improvements.
- [ ] Conclusion and appendices: installation, API reference, full diagrams and decision records.

## Live defense

- [ ] Show main flow working.
- [ ] Show one failure scenario.
- [ ] Show a booking trace across services.
- [ ] Rebuild a read model via event replay.
- [ ] Be able to explain the complete design and implementation.

## Optional extensions — only after mandatory scope is complete

Architecture fitness functions; real-time features; smart features; BFF/GraphQL; multi-tenancy; sustainability and cost analysis.

## Decisions and questions to resolve

- [ ] Confirm submission and defense dates.
- [ ] Choose language/framework, based on the student's experience and ability to explain the code.
- [x] Choose the BaaS approach: use S3, SNS and DynamoDB from AWS, with live synthetic verification; local emulations are not counted as managed BaaS. The brief does not explicitly require multiple vendors.
- [ ] Choose service boundaries, data ownership, gateway, broker, persistence, function runtime and observability tools.
- [ ] Specify reservation expiry, payment uncertainty/reconciliation, refund policy, ticket validity and event cancellation semantics.
- [ ] Specify SLI definitions, target values, measurement window and test conditions; do not present goals as measured results.
- [ ] Determine the frontend and operational environment needed for a reliable live demo.

## Implemented evidence (in progress)

- Order service: PostgreSQL event storage and replay, idempotent order creation and retrieval; local API integration tests. This does not complete the booking saga.
- Availability: atomic holds, expiry checks, payment-in-progress protection, release of active holds, and commit after a provider lookup verifies order, snapshotted amount and currency. Concurrency and mismatch tests exist. No authenticated service identity or safe full reconciliation workflow is implemented yet.
- Simulated payment provider: durable idempotent charge and full-refund records, lookup after an uncertain response, and tests for retries and duplicate refunds. This is not a real payment service; refund and commit coordination across services still needs a durable saga.
- Local development: three service APIs and PostgreSQL databases can be started using Compose. This is not the full application and does not yet satisfy the final one-command demonstration requirements.
- Ticket service: event-sourced ticket issuance, replay, unique codes, text download and atomic one-time check-in are implemented and have tests. The order saga, cancellation/refund integration, authorization and production-ready ticket verification are still outstanding; FR6 and FR11 remain open until the complete user flows are verified.
- Booking saga: order creation now atomically creates a persistent worker record; the worker holds capacity, handles success/decline, reconciles uncertain charge outcomes, commits allocation and requests ticket issuance before confirming. Database tests and live success, decline and timeout/retry scenarios passed. Compensation after unrecoverable post-payment failure, cancellation/refund workflows, broker-based communication, authentication and production-safe operational recovery remain open.
- Attendee cancellation: unused tickets are invalidated atomically, refunds are retried idempotently and sold capacity is released only after refund verification. Tests cover used-ticket rejection and refund timeout; local end-to-end smoke scenarios pass. Policy deadlines, authorized user access, organizer-wide event cancellations, and compensation for unrecoverable post-payment issuance failure remain open, so FR7 is not complete.
- Event management now includes draft creation/editing, ticket type creation/editing, moderation transitions, filtered search and a durable event-cancellation dispatcher. Local end-to-end tests cover two refunded orders, including a checked-in ticket, and an order cancelled while payment is in progress. Authentication/ownership, user management and other assignment requirements remain open.
- Local identity and access control now cover registration, login, profiles, session revocation, admin blocking, resource ownership checks and internal credentials. Live tests verify cross-user denial and blocked-user access. TLS, stronger service identity, rate limiting, production secret management and the BaaS requirements remain open.
- Broker and CQRS: transactional outboxes publish order and availability changes through RabbitMQ. A separate dashboard read model supports replay, sales, remaining capacity and revenue. The dashboard and broker-recovery smoke scripts passed in local testing. A dashboard UI, robust production replay, and broader operational evidence remain open.
- Notifications: a durable queue triggers local function invocations for simulated confirmation and cancellation messages, and a persistent reminder worker checks current order and event state. Messages are idempotent, owner-scoped, and removed after order redaction. A reconciliation worker refreshes pending reminder times when events move, with leases and retries. Eleven notification tests passed, and the local smoke test verified confirmation, moving an event earlier, reminder, cancellation, and user isolation. The provider is simulated, historic orders need backfill, managed FaaS deployment is not demonstrated, and asynchronous cancellation and notification delivery can still race.
- SLI foundation: persisted order events now produce rolling booking-completion and payment-resolution cohorts, with proposed targets, protected JSON/Prometheus endpoints and tests. An empty cohort reports no ratio. Deployment-wide collection, realistic measurements, alerting, and complete production tracing remain open; no SLO has yet been demonstrated in a representative environment.
- Local distributed tracing: OpenTelemetry propagates W3C context from new order requests through the durable booking saga, service calls, RabbitMQ outbox and notification function to Jaeger. The local smoke test verified these components in the same trace. The verification and limitations are documented in `docs/distributed-tracing.md`; scheduled reminders, dashboard consumers, production collection and other observability requirements remain open.
- Post-payment issuance compensation: a confirmed ticket-issuance conflict enters a durable flow that fences issuance, cancels unused tickets, refunds idempotently and releases a verified refunded hold. Tests cover concurrency, used-ticket refusal and retries; a fault-injection smoke test uses the real local payment, ticket and availability services. Operator alerting and other post-payment failure paths remain open.
- Allocation-commit compensation: a confirmed conflict causes the availability service to validate the matching charge and fence the hold before ticket blocking and refund. The fenced payment-in-progress hold and a sold hold can both be released only after verification of the matching refund; uncertain outcomes still retry. Concurrency tests cover a late commit. Operational handling of missing or corrupt data remains open.
- Payment circuit breaker: each booking worker fails fast after repeated provider failures and uses a single recovery probe, while the persisted saga retains its retry state. Local HTTP tests and an isolated payment-container stop/restart scenario verified recovery with one charge. Replica-wide coordination, breaker metrics, alerts and broader dependency coverage remain open.
- Local SLO monitoring: Prometheus scrapes the order service using a distinct metrics-only token and evaluates booking/payment SLO and scrape-failure rules. Synthetic rule tests cover alert timing and small/empty cohorts; a live smoke test checks scrape health and token isolation. The targets remain provisional and external alert delivery and representative measurements remain open.
- Local API gateway: Nginx exposes fixed service prefixes on port 8088, blocks internal paths, strips incoming internal credentials and forwards sessions and trace context. A local end-to-end smoke test verifies routing, access controls and the booking flow. Direct local ports, TLS, rate limiting and production edge security remain open.
- Web application: attendee, organizer and administrator views cover the main event, booking, ticket, moderation and dashboard workflows. Role-scoped list APIs and mocked DOM tests were added, and a gateway smoke test checks the lists against live services. A real-browser visual and accessibility review and remaining production security work are still needed.
- Saga operations: administrators can inspect recorded failures, schedule a safe retry and view an audit history. A local Prometheus alert reports repeated failures. External paging, escalation, audit retention and recovery for database-wide outages remain open.
- Gateway rate limiting: per-IP login, registration and check-in limits return HTTP 429; an isolated gateway test checks bursts, normalized paths and forwarded-IP spoofing. Direct local service ports bypass these limits, and production proxy trust, distributed limits, tuning and TLS remain open.
- Current documentation: [architecture](architecture.md), [implemented event catalog](event-catalog.md), [proposed migration](migration-plan.md) and [twelve-factor assessment](twelve-factor.md) record the implementation and gaps. The migration is hypothetical. Hexagonal organization is not yet complete in each service. The final PDF report and measured validation remain outstanding.
- Ticket-derived CQRS: sanitized ticket events now use a transactional outbox and RabbitMQ to update dashboard issued, checked-in and cancelled counts. Local unit/integration tests and a live local issuance, check-in, event-cancellation and replay scenario passed; replay leaves payment and ticket event counts unchanged. Production-scale replay, tracing for ticket events and broader redaction/retention remain open.

- Ticket application boundaries: issuance, ownership checks, organizer check-in, cancellation and issuance blocking are routed through framework-independent use cases and ports. Tests use in-memory fakes to exercise verification and authorization failures; PostgreSQL concurrency checks remain in the repository. Ticket state-transition policy has since moved into domain decisions executed under PostgreSQL locks; additional architectural work remains across the project.

- Ticket domain decisions: issuance and blocking rules, check-in eligibility and order-wide cancellation now run independently of the database. Domain tests and existing PostgreSQL concurrency tests cover these rules. Atomic locking and event persistence remain adapter responsibilities; other services still need architectural work.

- Payment simulator application boundaries: charge, refund and lookup use cases now depend on a repository port; retry matching and refund eligibility are domain rules. Independent tests and PostgreSQL concurrency tests cover these rules. The provider remains a simulator, and other services still need hexagonal restructuring.

- Availability paid-hold boundaries: verification orchestration now uses application ports, and matching charges, compensation fences and refunded releases use framework-independent domain decisions. Existing PostgreSQL tests cover concurrent transitions and overselling. Other availability workflows and other services still need architecture work.

- Reservation boundaries: request validation, event and price checks, retry matching and capacity decisions are domain functions, called under existing transaction locks. Database time still controls expiry. Independent and concurrent database tests cover exact capacity, competing orders and repeated requests for the same order. Event-management boundaries and other services remain to be improved.

- Event management domain checks: editing restrictions, ticket-type changes, minimum ticket types for submission and capacity reductions are validated in framework-independent domain functions. The availability suite passed 53 tests, including existing PostgreSQL integration tests. Event authorization and orchestration still need further separation from HTTP handlers.

- Event authorization: owner, organizer and administrator checks use framework-independent application functions. The availability suite passed 59 tests, including existing HTTP authorization coverage. The updated container still needs rebuilding and live verification; event-management orchestration remains to be separated.

- Event-management workflows: creation, visibility, editing, transitions and ticket-type management use a repository port and application-level authorization. The user reported 66 passing availability tests, including fake-repository workflow and existing HTTP/database tests. The running container has not yet been rebuilt with this batch; search and managed-list boundaries remain to be improved.

- Event search and managed lists: application workflows validate filters, pagination and role scope before accessing the repository. The user reported 71 passing availability tests, including fake-repository and existing database/HTTP coverage. The latest application changes still require rebuilding and verifying the running container.

- Event-management deployment verification: the user rebuilt and started availability, then reported a passing local security smoke test covering identity, roles, ownership, internal access and blocked sessions.

- Dashboard application boundaries: event ownership and administrator-only replay use framework-independent workflows and a projection port. Fifteen dashboard tests passed, including rollback and inaccessible-source scenarios. Source adapters and consumer orchestration still need further separation.

- Notification email-review rules: retry evidence, acceptance details, stale delivery detection and suppression clearance/version checks now live in framework-independent domain functions. All 57 notification tests passed, including database and concurrency coverage. Live email remains disabled; the updated notification container has not been rebuilt.

- Notification email eligibility: order/identity matching and reminder timing are framework-independent decisions, with authoritative data still fetched by the worker. Malformed identity data is routed to review. All 61 notification tests passed, including provider-ambiguity and fixed-clock reminder tests. Live email remains disabled.

- Identity application boundaries: registration roles, administrator authorization, self-block prevention and pagination are framework-independent rules, with account workflows using a repository port. Eight identity tests passed, including registration, login, session expiry and block/revocation. Production identity, stronger service authentication and other architectural gaps remain.

- Controlled SLI evidence: three real local synthetic bookings matured in the rolling window; booking and payment each measured 3/3 within their deadlines. Data was removed afterward and the sample is not representative production evidence. A marked event seeding helper passed three fake-service tests and a disposable live repeat-run test.

- Targeted browser review: signed-out discovery was inspected at desktop and 390-pixel widths; a mobile decorative overlap was removed. Keyboard focus and Escape dismissal were checked for the sign-in dialog. Eight UI tests passed. Signed-in views, assistive technologies and a complete accessibility audit remain outstanding.

- Notification function planning: supported cancellation reasons, order-state checks, reminder timing and message construction are framework-independent decisions. All 65 notification tests passed. The worker still relies on HTTP adapters and broker orchestration; live email remains disabled.

- Latest local defense rehearsal: after the notification-worker update, the traced notification scenario, gateway booking/ticket/dashboard flow and dashboard ticket-state/refund/replay scenario passed. Replay replaced the local read model from retained source events. Ticket S3 credentials were renewed for one hour; the rehearsal is local and not a production availability guarantee.

- Local email provider simulation: opted-in confirmation, reminder and cancellation messages can be captured by a local-only provider and viewed by their owner. Provider-tagged jobs keep the simulator and SES separate; feedback from SES is rejected for simulated jobs. Migration `009` is applied to the local development and test databases. The live synthetic scenario passed for all three message kinds, user isolation and opt-out. The simulation does not send real email; SES remains disabled. Seventy-three notification tests and ten interface tests passed after this addition.
