# EventHub — requirements and verification checklist

Source: Final Project Description.pdf, sections 1–8. Status: planning; unchecked items are not yet implemented or verified. This checklist tracks the full assignment, not a reduced scope.

## Project and delivery

- [ ] Individual project, submitted before the last course session (calendar date to confirm).
- [ ] Working application, source repository, PDF report, and mandatory live defense.
- [ ] Justify important choices, identify code locations and discuss limitations.
- [ ] Keep infrastructure work within application-level scope: no real cloud provisioning, Kubernetes, IaC or deployment pipelines required; local Compose is allowed.

## Functional requirements

- [ ] FR1: Registration, login, attendee/organizer/administrator roles and profile. Verify authentication and role authorization.
- [ ] FR2: Organizer creates, edits, publishes and cancels events with venue, date, category, ticket types, prices and capacity. Verify permissions and state changes.
- [ ] FR3: Browse and search by keyword, date, category and city. Verify each filter and combinations.
- [ ] FR4: Select tickets and hold them for a limited time; never oversell under concurrent requests. Verify expiry, release and a concurrency test.
- [ ] FR5: Simulated external payment: success, failure and timeout. Verify all outcomes and recovery from uncertain payment results.
- [ ] FR6: Issue downloadable tickets after payment with unique verifiable codes. Verify validity and payment linkage.
- [ ] FR7: Attendee cancellation according to a refund policy; organizer event cancellation triggers refunds for all orders. Verify eligibility and all affected orders.
- [ ] FR8: Confirmation, reminder and cancellation notifications; email/SMS provider may be simulated. Verify triggers and failure handling.
- [ ] FR9: Organizer dashboard displays sales, remaining capacity and revenue per event from a CQRS read model. Verify values and replay.
- [ ] FR10: Administrator approves, suspends or removes events and blocks users. Verify permissions and effects.
- [ ] FR11: Validate ticket codes and prevent reuse. Verify valid, invalid and repeated check-ins, including concurrent attempts.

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

- [ ] Explain cloud-native characteristics and how components map to cloud, BaaS and FaaS models.
- [ ] Several business-capability services, each with clear responsibility and owned data; architecture diagram and database per service.
- [ ] Synchronous and asynchronous communication through a broker, plus gateway or equivalent; justify interactions and provide diagrams.
- [ ] Event-source both orders and tickets; persist sequences, replay state and handle event versioning. Justify state-based storage elsewhere.
- [ ] Build at least one event-derived CQRS read model and demonstrate rebuilding it by replay.
- [ ] Explicit booking/payment saga with coordination, failures and compensations; sequence diagrams and event catalog.
- [ ] Consider transactional outbox and idempotent consumers and justify their use or absence.
- [ ] Demonstrate timeouts, retry with backoff, and circuit breaker or fallback against a real failure scenario.
- [ ] Distributed tracing with OpenTelemetry or equivalent from entry point across services and broker to function; expose metrics and health endpoints.
- [ ] At least two SLIs with SLOs covering booking and payment; define measurements and report actual results.
- [ ] Describe migration from an existing monolith, extraction order and reasons; link plan to relevant code.
- [ ] Use at least three BaaS for non-core capabilities; explain and show usage in code.
- [ ] Implement at least one event-triggered, stateless, short-lived function; justify function versus service.
- [ ] Apply hexagonal architecture in each service: domain, use cases, ports and adapters; test domain without framework, database or network.
- [ ] Address all twelve factors or explain non-applicability in a report table and code.
- [ ] Use at least four justified design patterns, with code references.
- [ ] Automated unit and integration tests and contract or end-to-end tests for main flow; API documentation and one-command local startup.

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
- [ ] Confirm with instructor whether local emulations count as BaaS, and whether three capabilities from one provider satisfy the requirement; the brief does not settle these details.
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
