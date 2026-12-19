# Local API gateway

The Nginx gateway listens at `http://127.0.0.1:8088` in the local Compose setup and serves the web application at `/`. Its liveness endpoint is `/health/live`. It routes the following fixed prefixes to service APIs, removing the prefix before forwarding:

| Gateway prefix | Target service | Example |
| --- | --- | --- |
| `/api/identity/` | Identity | `/api/identity/login` |
| `/api/orders/` | Orders | `/api/orders/orders` |
| `/api/availability/` | Events and availability | `/api/availability/events` |
| `/api/tickets/` | Tickets | `/api/tickets/orders/{order_id}/tickets` |
| `/api/notifications/` | Notifications | `/api/notifications/messages` |
| `/api/dashboard/` | Dashboard | `/api/dashboard/events/{event_id}` |

Only these service names are permitted. The simulated payment provider is called by services and is not exposed through the gateway. Paths under each service's `/internal/` are blocked at the gateway, and incoming `X-Internal-Key` headers are removed before forwarding. The gateway passes bearer sessions and trace context through; each service remains responsible for authentication, authorization and ownership checks. An order's relative `Location` header is rewritten to a gateway URL. Query strings are preserved.

Run `python scripts/gateway_smoke.py` using the orders virtual environment to test registration, login, event setup, booking, tickets, dashboard, notifications and trace propagation through the gateway. The script also checks that internal paths are blocked and that a supplied internal key cannot access a worker-only endpoint.

The gateway applies per-source-IP limits to login (20 requests per minute, burst 10), registration (12 per minute, burst 6) and check-in (60 per minute, burst 15). When a limit is exceeded it returns JSON with HTTP 429 and `Retry-After: 60`. Forwarded client-IP headers are not trusted for the rate-limit key. These are local defaults, not production-tuned limits: users sharing an IP also share its bucket, each gateway instance has its own counters, and restarting it clears them. `scripts/gateway_rate_limit_smoke.py` checks these limits with a separate disposable gateway, without consuming the main gateway's buckets or creating accounts.

This is a local application gateway, not a production edge: it has no TLS, centralized authentication or network isolation. Direct service ports remain exposed on localhost for development and bypass the gateway's rate limits, so service-level authorization and internal credentials remain necessary. A deployment behind a trusted proxy would also need a carefully configured client-IP policy and shared rate limiting. Swagger/OpenAPI documentation should currently be opened on the individual service ports listed in the README; those pages are not configured to work under the gateway prefixes. Nginx access logs may contain request paths with resource identifiers.
