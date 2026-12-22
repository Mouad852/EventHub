# EventHub web application

Start the local Compose stack and open http://127.0.0.1:8088/ . The gateway serves the static web application and forwards its API requests. The interface does not need a JavaScript build step or an external font service.

- Visitors can search published events by keyword, city, category and date. Registration supports attendee and organizer roles; administrators use an existing administrator account.
- Attendees can view ticket types, book, see their order history and ticket codes, download tickets, request cancellation and read messages. Payment is simulated. A booking submission retains its idempotency key in the current tab if the response is lost, so retrying that selection does not immediately create another order.
- Organizers can create and edit events and ticket types, submit or cancel events, view their event dashboard, and check in tickets.
- Administrators can list and moderate events, block or unblock users, rebuild the dashboard, review failed booking steps and check in tickets. The [booking issues view](saga-operations.md) offers audited retry scheduling without bypassing payment checks. Authorization remains enforced by the backend APIs.
- All signed-in users can update their display name and read their messages. When the local email simulator is running, opted-in users can also view simulated email captures on the Messages page; no actual email is sent.

Order, event-management and user lists support pagination; the notifications API currently returns at most 100 messages without pagination. Dashboard figures are eventually consistent. A pending booking or cancellation may take time, and the booking page has a refresh button. Event creation and first-ticket creation are separate API requests; if the ticket request fails, the draft event remains and the organizer can add a ticket type from Manage.

The browser stores the opaque session token in `sessionStorage` for the current tab. Signing out clears private content and attempts server-side revocation. If the identity service is unavailable, the application says that server revocation could not be confirmed. The gateway has local rate limits, but direct service ports bypass them. This local-development session handling, HTTP-only gateway, direct ports and lack of production secret management need further security work before public deployment. A visual, responsive and keyboard-accessibility review in real browsers is still required.

The UI interaction tests use Node.js and jsdom, outside the served frontend directory:

```powershell
cd tests\ui
npm ci
npm test
```

The tests use mocked API responses to cover booking and retry behavior, organizer creation, administrator approval, text escaping, and sign-out on a failed revocation. `scripts/gateway_smoke.py` separately exercises real local services, including role-scoped order and event lists. A local browser check covered the signed-out discovery view at desktop and 390-pixel viewport widths, absence of horizontal overflow at the latter, and keyboard access to and dismissal of the sign-in dialog. Decorative hero artwork is hidden on small screens to prevent overlap with text. This targeted check is not a full accessibility audit or a review of every signed-in view.
