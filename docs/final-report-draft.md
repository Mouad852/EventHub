# EventHub: Cloud Application Development

## Working report - verification and final review required

EventHub is an event management and ticketing platform built as a set of cooperating services. This report presents its requirements, design and local validation. Payments and email delivery are simulated; the limitations and remaining work are discussed at the end.

## 1. Context and problem

Organizing an event involves more than publishing a date and selling tickets. Organizers must control capacity and check admissions, while attendees need a reliable way to find events and receive their tickets. An administrator oversees the platform and approves events before publication.

The main technical challenge is keeping these actions consistent across services. Two attendees may try to buy the last seat at the same time, or a payment response may be delayed after a charge has been processed. EventHub addresses these cases with reserved capacity, durable booking steps and payment verification before ticket issuance.

The application runs locally with Docker Compose. Optional AWS services provide document storage, messaging and audit capabilities. The local deployment demonstrates the design; it is not a production deployment.

## 2. Requirements and scope

The project implements the eleven functional requirements in the course brief. Its main users and their responsibilities are summarized below.

| User | Main actions |
| --- | --- |
| Attendee | Discover events, book and pay for tickets, receive notifications, and cancel an eligible booking. |
| Organizer | Create events and ticket types, monitor sales, cancel events and check tickets at entry. |
| Administrator | Approve events, moderate content and manage access to the platform. |

A booking reserves a limited quantity before payment is processed. Tickets are issued only after the payment and allocation are verified. When a booking cannot be completed, the workflow attempts to refund the payment and release capacity. Attendee cancellation gives a full refund when all tickets on the order are unused. Organizer cancellation uses a forced full-refund path, including checked-in tickets; no event-time deadline is currently imposed.

The design also aims to prevent overselling, recover from interrupted work, protect user data and make service behavior observable. These goals are evaluated through the local tests and demonstrations in Section 5. They do not constitute proof of behavior under every possible failure.

The course requires a local startup, source code, a PDF report and a live defense. AWS integrations are optional at startup. The three selected managed capabilities are provided by one cloud vendor; acceptance of that interpretation rests with the course evaluator.

## 3. Solution design

### 3.1 Services and ownership

[[architecture]]

Figure 1 shows the main local components. Identity owns accounts and sessions. Availability owns event records, ticket types, inventory and holds. Orders owns order event streams and the durable booking saga. The payment simulator owns simulated charges and refunds. Tickets owns ticket event streams and check-in. Dashboard owns a derived read model. Notifications owns messages and reminders. Each service uses its own PostgreSQL database; its clients use service APIs or published events rather than querying its tables directly.

The static frontend and Nginx gateway provide a single client entry point. FastAPI exposes explicit HTTP contracts and OpenAPI documentation. Python was selected for a consistent implementation across APIs and workers, while PostgreSQL transactions provide durable storage and row locking. RabbitMQ decouples consumers from source writes. These choices keep local setup practical; they do not by themselves prove production scalability.

### 3.2 Communication and transaction boundaries

The booking worker uses synchronous HTTP to obtain a hold, query or submit a simulated payment, commit allocation and request ticket issuance. The response is needed to decide the next saga step. Each service call has a timeout. An uncertain payment is reconciled by lookup using the same idempotency key; a timeout is not treated as a decline.

Order, availability and ticket changes are written to transactional outboxes. Relays publish them to RabbitMQ after the source transaction commits. Dashboard and notification consumers can then process events asynchronously. Outbox publication is at least once: a relay can publish successfully and crash before recording success. Consumers therefore need stable identifiers and duplicate handling. Ticket codes and attendee identifiers are excluded from the relevant dashboard messages.

### 3.3 Booking, cancellation and consistency

[[sequence]]

An order request atomically creates an order event and saga state. The worker obtains a time-limited hold under inventory locks, begins payment, obtains or reconciles the charge, commits the allocation and requests tickets. The ticket service independently checks the hold and charge before issuance. The order is confirmed after issuance succeeds.

An active hold can expire, but a hold in payment progress is protected from expiry until the payment outcome is reconciled. A confirmed post-payment allocation or ticket-issuance conflict starts a compensation path: the workflow fences late allocation or issuance, obtains a verified refund and releases capacity. Used or inconsistent tickets can require manual review. This is a durable saga, not an atomic transaction spanning services. Temporary intermediate states and some unresolved failures remain possible.

### 3.4 Event sourcing and CQRS

Orders and tickets store versioned events and rebuild their current state by replay. Stored events currently use version 1; replay rejects unknown versions rather than silently accepting them. There is no general event-upcasting or legacy-baseline import yet. Other services primarily store current state, because their existing operations need a current record; selected availability changes are emitted as versioned projection snapshots.

The dashboard consumes order events, availability snapshots and sanitized ticket events to calculate sales, remaining capacity, revenue by currency and ticket states. It handles duplicates and out-of-order revisions. An administrator can rebuild the projection from retained source records inside a transaction. Replay changes the read model and does not issue tickets or payments. The implementation currently fetches all retained records into memory; pagination and a cross-service cutover watermark remain open.

### 3.5 Architecture, patterns and cloud services

The service boundary is expressed through domain decisions, application workflows, ports and adapters. Examples include order replay and event-store interfaces; booking saga orchestration using service, storage and tracing ports; ticket issuance and cancellation decisions; identity account workflows; availability payment and reservation decisions; dashboard access workflows and source adapters; and notification event workflows. These decisions can be tested without starting FastAPI or a database. This restructuring is not yet complete in every service and worker; some HTTP, persistence and orchestration concerns remain coupled.

[[hexagonal]]

The order saga illustrates the dependency direction. The worker assembles adapters and invokes the saga runner. The runner depends on domain rules and ports for storage, remote services and tracing; PostgreSQL, HTTP and OpenTelemetry implement those ports. The PostgreSQL adapter keeps the saga claim, event append and state update in one transaction. Tests replace the ports with fakes to exercise orchestration independently, and database tests separately check locking and rollback.

Four useful patterns are visible in the code. The Repository pattern separates application workflows from PostgreSQL operations. Adapters isolate HTTP, storage and provider integrations. The saga coordinates a long-running booking across owned databases with explicit compensation. Transactional outbox and idempotent consumers connect source transactions to asynchronous delivery. The dashboard is an application of CQRS and event projection. A process-local circuit breaker protects worker calls to the payment simulator; it is not coordinated across worker replicas.

The AWS design uses three separate managed backend capabilities for non-core work. They are different services with different responsibilities, although they share one cloud provider. This follows the brief's wording, which asks for three BaaS but does not specify three vendors. The course evaluator determines the final interpretation.

| Managed capability | Use in EventHub and reason for the choice |
| --- | --- |
| Amazon S3: object storage | The ticket service stores and retrieves a generated ticket document after checking ownership. Managed private object storage avoids running a separate file-storage service. The ticket event stream remains the source of truth; a downloaded document alone is not proof that the ticket remains valid. |
| Amazon SNS: messaging | A notification outbox publishes a minimal NotificationAvailable signal to a private topic. Managed messaging decouples the local application from the audit function. The signal contains an event identifier and version, not the recipient or message body. |
| Amazon DynamoDB: managed database | The audit function writes a small record for the notification signal to a managed table. Conditional writes limit duplicate audit records during the retention window, and expiry is configured. This table is an operational audit ledger, not the order or notification database. |

These are non-core capabilities: booking, inventory and payment decisions remain in their owning services and databases. Local startup uses local ticket generation and simulated notification delivery; AWS integrations are enabled explicitly.

AWS Lambda provides the event-triggered function. SNS invokes it with a notification signal; the handler validates the source and event, writes an idempotent audit record and returns. It is stateless with respect to its own execution, short-lived and suited to an intermittent event-triggered task, while DynamoDB stores the durable result. A continuously running service would add an always-on consumer for work that is already triggered by a managed event. Delivery can be retried, so the conditional write matters; a successful audit entry does not prove an email was sent.

On 19 December 2026 the S3 adapter stored and retrieved a disposable synthetic document, which was then deleted. A separate synthetic event passed through the local outbox, SNS, Lambda and DynamoDB; the audit record expires under the configured retention policy. Eleven Lambda unit tests also passed. The local event worker separately demonstrates a short-lived function boundary for notification processing. SES and its feedback worker remain disabled, and the local email simulator does not deliver to a real mailbox. Cloud requests can incur charges, temporary credentials expire, and the audit ledger needs an appropriate retention policy.

### 3.6 Security and observability

Identity provides role-based sessions and checks account status. Services enforce ownership where required; internal endpoints use a separate shared credential. The gateway blocks internal paths and applies local limits to selected routes. The orders database defaults to a loopback host binding; this Windows checkout uses an all-interface override because a WSL listener conflicts with port 5432, so the host firewall remains important. These controls are development-oriented: direct local service ports bypass the gateway, and production TLS, stronger service identity, secret management and privacy operations remain unfinished.

OpenTelemetry propagates booking context through the order API, saga, service calls, order outbox and RabbitMQ to the notification function. Jaeger displays traces. Prometheus scrapes protected booking and payment indicators. The gateway emits JSON access records with coarse service areas, status and timings, without query strings or authorization values. The booking worker emits JSON logs with trace identifiers when a trace context is active. Trace coverage is not complete for every worker and path, and logs are not consistently structured or centrally managed across all services.

[[trace]]

The trace figure shows selected start times and durations from a synthetic local booking observed in Jaeger on 20 December 2026. It omits other spans and does not imply a direct parent-child link between each selected row. Very short durations have a minimum visible bar width. The recorded data and capture procedure are available in the project documentation.

### 3.7 SLI and SLO definitions

Booking completion counts orders created in a rolling 24-hour window, old enough to have reached the deadline, and measures the fraction confirmed within 120 seconds. The proposed target is at least 99%. Payment resolution counts payment-start events old enough to reach the deadline and measures the fraction with a recorded success or decline within 30 seconds. The proposed target is at least 99.5%. A decline is a resolved payment, even though it does not complete a booking.

On 19 December 2026 the protected local endpoints initially returned empty cohorts. A controlled run then created three local bookings with a simulated payment provider and waited for the booking cohort to mature. Both the sample and the rolling endpoint reported booking 3/3 within 120 seconds and payment 3/3 within 30 seconds. Sample booking times were 1.272, 1.226 and 1.177 seconds; payment-resolution times were 0.107, 0.121 and 0.121 seconds. The sample data was removed afterward, so later rolling windows no longer include it. Three synthetic bookings cannot establish representative SLO attainment.

On 20 December 2026 a second local run created ten synthetic bookings while a separate Compose rehearsal was also running. The booking and payment samples were each 10/10 within their deadlines. Booking durations ranged from 7.926 to 8.101 seconds, and payment-resolution durations from 1.339 to 2.796 seconds. The entire rolling endpoint cohort at that moment was 12/12 for each indicator, including two other local bookings. The ten test bookings were removed afterwards. Neither local sample is representative of production traffic.

| Indicator and target | Measured local evidence |
| --- | --- |
| Booking: at least 99% confirmed within 120 seconds | 10/10 synthetic bookings met the deadline on 20 December; the rolling cohort was 12/12. |
| Payment: at least 99.5% resolved within 30 seconds | 10/10 synthetic payments met the deadline on 20 December; the rolling cohort was 12/12. |

### 3.8 Twelve-factor assessment

| Factor | Current status and remaining work |
| --- | --- |
| Codebase | One repository with independently built services; a release needs an exact revision. |
| Dependencies | Each service declares dependencies; version ranges and mutable base images limit reproducibility. |
| Configuration | Environment variables configure services; production secret management remains open. |
| Backing services | Databases, broker and optional cloud services attach through configuration; compatibility matters. |
| Build, release, run | Docker builds and Compose runs processes; immutable production releases are not demonstrated. |
| Processes | Durable state is external; the breaker and gateway limits remain process-local. |
| Port binding | Uvicorn and Nginx bind ports; production ingress and TLS remain open. |
| Concurrency | Workers coordinate with database locks; a two-replica last-seat scenario passed, while representative load testing remains open. |
| Disposability | Durable saga and queue state support recovery; all interruption cases are not proven. |
| Development and production parity | Local Compose is repeatable; no complete production comparison exists. |
| Logs | Container output exists; structured collection and retention need work. |
| Administrative processes | Scripts, migrations and recovery endpoints exist; production operations remain incomplete. |

### 3.9 Proposed migration

No actual monolith was provided or migrated. The proposed plan first establishes contracts and observability, then places a gateway in front of the existing application. Identity and event search are extracted before inventory. Inventory becomes a single-writer capability before booking and payment orchestration move. Tickets follow the stable payment and allocation boundaries; dashboard and notifications are migrated as downstream consumers. A strangler boundary supports gradual routing and branch by abstraction can isolate provider changes. Data migration, cutover fencing and reverse reconciliation require a separate rehearsal; routing traffic back alone would not safely reverse writes already accepted by new services.

## 4. Implementation and traceability

The implementation is organized around independently owned services. The following table connects the course requirements to their principal responsibilities. The project documentation provides the detailed mapping to source files and tests.

| Requirement | Principal responsibility |
| --- | --- |
| FR1 Accounts and access | Identity and role-based access. |
| FR2 Event management | Event creation, updates and cancellation. |
| FR3 Event search | Discovery of published events. |
| FR4 Reservation | Ticket inventory and timed holds. |
| FR5 Payment | Simulated payment and booking coordination. |
| FR6 Ticket issuance | Ticket creation and document access. |
| FR7 Cancellation and refund | Refund, ticket cancellation and capacity release. |
| FR8 Notifications | Messages, reminders and simulated email. |
| FR9 Organizer dashboard | Sales and attendance projections. |
| FR10 Moderation | Event approval and account management. |
| FR11 Check-in | One-time validation of a ticket. |

Concurrency and uncertain responses are handled explicitly. Database locks protect inventory and ticket transitions. When payment succeeds but booking cannot be completed, the saga coordinates the refund and release of capacity. These measures address the tested failure cases; they do not remove every distributed-systems risk.

## 5. Validation and observed results

On 20 December 2026 the local automated service suites passed in separate runs: orders 71, availability 71, payment simulator 14, tickets 44, identity 8, dashboard 18 and notifications 85, for 311 service tests. Eleven Lambda unit tests, eleven frontend tests, three seed-helper tests and 38 static domain and application boundary checks also passed. The boundary checks inspect imports and do not prove that every service or worker is fully hexagonal. The suites include domain, HTTP and PostgreSQL integration cases; they are not a production load test.

The local security demonstration passed for identity, role and ownership checks, internal access and blocked sessions. A targeted browser review checked signed-out discovery at desktop and 390-pixel widths, and verified keyboard access to and dismissal of the sign-in dialog; it is not a full accessibility audit. A separate disposable payment-provider outage opened the circuit breaker and the persisted booking resumed with one charge. A tracing and notification demonstration observed one trace spanning the order service, booking worker, availability, payment, ticket service, outbox and notification function; it also checked confirmation, reminder rescheduling and cancellation. A local email-simulator scenario verified confirmation, reminder, cancellation, user isolation and opt-out; it did not send real email. A gateway scenario passed with booking, ticket download, dashboard, notifications, tracing and access checks. A separate dashboard scenario checked ticket issuance, check-in, event refund and the same projection after replay. Earlier local tests exercised concurrent reservations, check-in races and compensation. The scenarios should be rehearsed again for the final defense after the submitted revision is frozen.

Test outcomes are tied to a local Docker environment, a simulated payment provider and disposable data. They do not establish production availability, throughput, complete failure coverage or representative SLO compliance. The measured SLI samples contained three and ten synthetic local bookings, as described above.

On 20 December 2026 a separate local Compose project was built from a source snapshot with example configuration and fresh volumes. It passed event approval, booking, ticket issuance, dashboard projection, notification and check-in. With two booking-worker replicas, two concurrent requests for one remaining seat produced one confirmed order and one cancelled order. The same scenario also passed using an extracted working-snapshot archive; documentation was updated afterwards. Temporary containers and volumes were removed. The rehearsal used an isolated project name, a separate database container name and an ephemeral gateway port to coexist with the existing stack. The source snapshot included uncommitted changes; it is not a rehearsal of the final committed submission revision or a load test.

## 6. Critical discussion and remaining work

The decomposition makes state ownership and compensation explicit, but introduces network calls, eventual consistency and operational complexity. A single transaction would be simpler within a monolith, but cannot atomically control a separate external payment provider. Durable saga state and idempotency make uncertainty visible and recoverable for covered cases, at the cost of more states and operator work.

The project still needs a final review of every mandatory requirement, complete domain/port separation across all services and workers, a reproducible release and clean-checkout rehearsal, representative measurements, stronger production security and a practical retention strategy. Read-model replay is currently unbounded. The email simulator is local-only and cannot prove real mailbox delivery; an interrupted simulated submission may still require operator review. The AWS-only BaaS interpretation is explained above; its acceptance is ultimately an assessment decision. SES is disabled and must not be presented as verified live delivery.

The live defense must demonstrate a normal booking, a failure and recovery, one booking trace and a projection rebuild. The current checkout has uncommitted work, so the final repository revision must be chosen and reviewed separately. This draft must be updated with the final measured evidence and any course-specific submission details before submission.

## 7. Conclusion

EventHub combines isolated services, explicit business boundaries, event-sourced orders and tickets, a rebuildable dashboard and a durable booking saga. Local tests and targeted demonstrations show key flows and selected failure recovery. The remaining work is to close the listed implementation and evidence gaps, rehearse the live defense and ensure the final report reflects the exact submitted revision.

## Appendix: local verification and references

To run EventHub locally, install Docker Desktop and Docker Compose, copy the example environment file, set unique local credentials and start the services as described in the README. The application is available through the local gateway. Existing database volumes may require any missing numbered migrations to be applied in order.

The repository includes service tests and demonstration scripts for the booking saga, access control, payment recovery, dashboard replay, notifications and observability. Some scripts create disposable data, and dashboard replay replaces the local projection. The README explains their prerequisites and commands.

The project documentation contains the detailed requirement-to-test mapping, API contracts, architecture decisions, migration proposal, AWS setup and defense preparation. The assignment source is the course's Cloud Application Development Final Project Description, sections 1-6.
