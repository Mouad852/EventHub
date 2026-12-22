# Email delivery foundation

Real email sending is disabled by default. The in-app `sent` response means the notification was recorded; it does not mean an email was delivered. The default Compose stack starts a local-only email simulator that captures a simulated delivery for opted-in users without contacting any email provider. No SES sender has been configured or verified and no live email has been sent.

Each user has an email preference, off by default, available in Profile and through `GET /preferences` and `PUT /preferences/email`. It applies to confirmation, cancellation and reminder emails; in-app messages are unaffected. The authenticated user can only access their own preference. When `NOTIFICATION_EMAIL_ENABLED=true`, a new notification and its email delivery record are inserted in the same transaction only if the user has opted in. Enabling email later does not backfill notifications created while it was off.

Opting out immediately cancels pending or claimed email jobs. It does not requeue them if the user opts in again and does not undo an email already submitted. The opt-out operation uses the same per-user lock as the sender; if a send is already in flight, the preference update waits for that attempt to finish. Cross-service changes and requests that have already escaped a failed process still require operational review. The preference stores a user ID and latest update time; historical consent records, account-deletion handling and a retention policy are not yet implemented. The preference by itself does not establish a legal basis or prove a mailbox is verified.

The worker in `services/notifications/app/email_delivery.py` supports isolated `simulated` and `ses` modes. Compose starts only the local simulated worker; SES mode requires a separately configured worker. Do not enable SES for real users until the remaining items below are addressed.

## Local simulated email

Apply notification migration `009_simulated_email.sql` to existing development and test databases before starting the updated API or worker. New Compose database volumes apply it during initialization. For an existing local development database, run from the project root:

```powershell
Get-Content -Raw services\notifications\sql\009_simulated_email.sql | docker compose exec -T notifications-db psql -v ON_ERROR_STOP=1 -U eventhub -d eventhub_notifications
```

Run `scripts/init_test_databases.ps1` to update the separate test databases. Then restart the updated API and local simulator:

```powershell
docker compose up -d --build --no-deps notifications notification-simulated-email
```

Users must opt in through Profile before a new message is created. The existing notification and delivery job are committed together; the worker rechecks order, identity, event, opt-out and suppression state. The simulator records a local receipt and never connects to an email server. The owner can view the captured message through `GET /simulated-emails` and the Messages page. The endpoint is authenticated, owner-scoped and marked `no-store`. Redacting an order removes its message and receipt through a foreign key. Opting out cancels pending/claimed work; it does not delete receipts already captured. Enabling email after a message was created does not backfill it.

Each delivery records `provider` as `ses` or `simulated`; migration `009` assigns pre-existing deliveries to `ses`. Workers claim only their configured provider, and SES feedback refuses to process simulated jobs. Administrator review lists include the provider so an operator can distinguish the two. A crash after a receipt is captured but before acknowledgement can still leave a job in `SENDING` or `REVIEW`; it is not retried automatically. The capture operation is idempotent, but administrative review remains necessary to resolve an interrupted attempt. The provider tag must not be changed casually to transfer jobs between modes.

To run the local scenario after starting the simulator, use `scripts/simulated_email_smoke.py` with the orders virtual environment. It creates disposable users and verifies confirmation, reminder, cancellation, isolation and opt-out without sending external email. To disable simulation, set `NOTIFICATION_EMAIL_ENABLED=false` in `.env` and recreate the notification API and simulated worker. Pending simulated jobs remain provider-tagged and paused; if simulation is re-enabled, eligible pending jobs can be processed. An SES worker will not claim them. This is an application-level simulation, not evidence of real email delivery.

## Processing and failure states

The worker claims a pending record, takes the same per-order advisory lock used by local cancellation and redaction, and checks both the local cancellation/redaction records and the current order, user and (for reminders) event state. While the lock is held, local cancellation or redaction waits for the in-flight provider call to finish. Checks of other services are not a distributed transaction: their state can change after it is read, an order cancellation event can arrive late, and a message already submitted cannot be recalled. The SES client is configured with one total attempt to prevent hidden SDK retries.

The worker commits `SENDING` before calling SES. A successful response becomes `ACCEPTED` with the SES message ID; it does not prove delivery. A provider exception becomes `REVIEW` because the email may have been accepted despite the error. If the process crashes after recording `SENDING`, that state remains unresolved and is not automatically retried. A claimed record that has not started submission can be reclaimed after its lease expires; a stale worker must still own its lease to enter `SENDING`. Confirmed cancellation becomes `CANCELLED`, and a temporary eligibility-check failure returns to `PENDING` for retry. Redaction deletes the local notification and its delivery record through the foreign key.

Administrators can inspect `REVIEW` and stale `SENDING` records through the notification service's administrator-only API:

- `GET /admin/email-deliveries/review` lists review items and submissions unchanged for at least two minutes. It returns identifiers, provider and status, not recipient addresses or email content.
- `POST /admin/email-deliveries/{message_id}/resolve` accepts `action` (`retry`, `accepted`, or `cancel`), a short `reason`, and the `expected_updated_at` returned by the list. A changed record yields 409 and must be refreshed. For `retry`, the administrator must explicitly provide `confirmed_not_accepted: true` after establishing the provider did not accept the message. For `accepted`, provide the confirmed `provider_message_id`. Do not put personal information or message content in the reason.
- `GET /admin/email-deliveries/{message_id}/history` shows administrator decisions and timestamps. Review decisions and the state change are committed together; local redaction deletes this audit history with the notification.
- `GET /admin/email-deliveries/{message_id}/events` lists locally recorded delivery, bounce, complaint and reject events without exposing the provider's raw event payload.

All four endpoints require an administrator session. The application gateway exposes them under `/api/notifications/`. A review decision waits for the same per-order lock as a worker and returns a conflict if a submission is in progress. Locking cannot eliminate uncertainty if a network request has already escaped the process; operators must verify the provider outcome before a retry. `ACCEPTED` does not prove inbox delivery. A reminder rescheduled beyond its window is placed in review. Existing SNS audit events do not drive this email worker.

## SES feedback processing

The disabled feedback consumer in `services/notifications/app/email_feedback.py` is designed to read SES configuration-set events delivered in SNS envelopes through an SQS queue. It validates the expected topic, AWS account, configuration set, notification tag and provider message ID, and deduplicates repeated SNS message IDs. Its transaction stores only event type, bounce type, provider ID and identifiers, not the raw event or recipient email. An authenticated feedback event can resolve an uncertain submission; if a retry is already queued, the worker instead moves that delivery to `REVIEW` so an operator can investigate. Duplicate events published under different SNS message IDs may still produce multiple history rows.

Permanent bounces and complaints create a conservative suppression for the whole user ID, and the email worker checks it under a per-user advisory lock before submitting. Transient bounces do not automatically suppress. Suppression also applies if a user later changes their email address. Administrators can review and clear the local suppression:

- `GET /admin/email-suppressions` lists user IDs, reasons and versions without email addresses.
- `POST /admin/email-suppressions/{user_id}/clear` requires `reason`, the `expected_version` from the list and `confirmed_recipient_safe: true`. Administrators must independently establish that it is appropriate to resume sending; the application does not verify the address itself. A newer feedback event changes the version, so a stale clear request returns 409. A concurrent send or suppression update holds the same user lock.
- `GET /admin/email-suppressions/{user_id}/history` shows clear decisions and administrator IDs. Keep personal information out of the reason.

These endpoints require an administrator session and are exposed through the gateway under `/api/notifications/`. Clearing only removes EventHub's local suppression: it does not remove an address from any SES suppression list, and it does not requeue messages already cancelled because of suppression. Pending messages may become eligible for submission after a clear if a sending worker is running. Suppressions and their clear audit records contain user identifiers and are not automatically deleted when an individual order is redacted; retention and account-deletion policy remain to be designed.

No feedback topic, queue, subscription or SES configuration set has been provisioned, and this consumer is not running. The checks of fields in an event do **not** authenticate its sender. Before enabling it, restrict SNS publishing and the SQS queue policy to the intended SES/SNS source and account, restrict queue access to the consumer role, configure encryption, least privilege and dead-letter handling, and verify those policies. SES event payloads in the queue and dead-letter queue can contain email addresses and other personal data, even though the database stores only a minimal summary; configure access, retention and monitoring accordingly. Unmatched or invalid events are left in the queue for redrive instead of being silently discarded. This includes events for notifications already redacted, which need a privacy-aware operations procedure. The SES sending adapter requires an explicit configuration set so feedback can be published.

## Before live use

Choose and verify a sender identity, check the SES region's sandbox and recipient restrictions, configure short-lived credentials with the minimum sending permissions, and implement consent and suppression management appropriate to the application. SES's [sandbox documentation](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html) describes recipient restrictions. Configure and verify the feedback infrastructure, monitoring and an operational procedure for checking provider evidence before resolving uncertain sends. Review how to handle a cancellation or redaction that occurs while a request is already in flight, and test the complete flow with explicitly authorized test recipients before enabling email. AWS notes that SES may accept a request even if the caller receives an error ([SES sending process](https://docs.aws.amazon.com/ses/latest/dg/send-email-concepts-process.html)).
