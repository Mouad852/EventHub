# AWS integration plan

The assignment calls for at least three BaaS capabilities and an event-triggered function. The project uses AWS only: S3 for object storage, SNS for managed messaging and DynamoDB for the audit database, with Lambda as the event-triggered function. These are three distinct capabilities from one vendor; the brief does not explicitly require separate vendors, though final assessment remains with the course evaluator. Infrastructure provisioning is outside the assignment's application-level scope. The integrations have been connected and tested. SNS/DynamoDB are used for audit signals; they do not provide real notification email delivery.

## Ticket documents: S3 adapter

Ticket downloads default to local generation. The optional S3 adapter writes and reads the current text document after ownership is checked; it uses S3-managed encryption and verifies the returned bytes. The PostgreSQL event stream remains the source of truth for ticket status. A downloaded document is not proof that a ticket is still valid: check-in must validate its code against the service.

The development bucket was created in `eu-west-3`; its name is recorded locally in the ignored `.eventhub-aws-bucket` file. To start the ticket service in S3 mode from the project directory, run:

```powershell
.\services\orders\.venv\Scripts\python scripts/start_aws_tickets.py
```

The script uses the existing AWS CLI credential chain and obtains a one-hour federated session restricted to reading and writing the bucket's `ticket-documents/` prefix. The temporary credentials are provided to the ticket container as environment variables and can be viewed by users with Docker access. They expire after one hour; run the script again to renew them, otherwise S3-backed downloads return 503. The script requires permission to obtain an STS federation token and the underlying IAM identity must itself have the needed S3 permissions. A normal `docker compose up` uses the default local mode again. Never commit credentials or put them in chat. For deployed workloads, use an IAM role and automatically refreshed credentials instead.

The development bucket blocks public access, requires TLS, uses S3-managed encryption and expires ticket documents after seven days. The temporary workload session permits only `s3:PutObject` and `s3:GetObject` on `arn:aws:s3:::<bucket-name>/ticket-documents/*`; no public ACL is needed. Content-addressed objects may retain older documents after ticket status changes until expiry, so retention and deletion must be reviewed for production use. Every S3-mode download performs a PUT and a GET and may incur charges. See [S3 pricing](https://aws.amazon.com/s3/pricing/) and [AWS credential guidance](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html).

The adapter has local fake-client and AWS SDK stub tests. A live adapter upload/download and the gateway booking and ticket-download flow both passed against the bucket. The disposable direct test object was removed; the gateway test document expires under the lifecycle policy.

On 19 December 2026, `scripts/aws_ticket_storage_smoke.py` again stored and read a synthetic document through the actual adapter, then deleted its own test object. This exercises the existing bucket with the configured AWS credentials; it does not create infrastructure and may incur normal S3 request charges.

## Identity and notification capabilities

- Cognito for managed identity: preserve role and ownership checks, blocking and session revocation when integrating it. Current identity is self-hosted.
- SNS for managed messaging: an optional transactional outbox and SNS publisher are connected to a private topic and Lambda subscriber. When enabled, each new notification and its outbox record are committed together. The worker publishes a minimal `NotificationAvailable` event with a stable notification ID; it never publishes email addresses or message bodies. Failed sends are retried with a lease. Publishing can succeed before the database records success, so subscribers must handle duplicate event IDs. Redaction deletes pending outbox records, but cannot retract an event already in flight or delivered. The audit signal does not drive email delivery; a separately configured delivery worker revalidates notification state, but real SES delivery remains disabled. Existing messages are not backfilled when enabling the option.
- Lambda and DynamoDB for an event-triggered audit ledger: the deployed handler accepts versioned `NotificationAvailable` signals only from the configured SNS topic. It writes the event ID and timestamps to DynamoDB with a conditional write so retries within the seven-day retention window do not duplicate an entry. It records no email, subject or body. DynamoDB TTL deletion is asynchronous; the conditional write also permits reuse after the retention window. Partial batch failures are safe to retry. This is an operational audit signal, not proof of email delivery or a replacement for the secure delivery consumer.

The stack was created in `eu-west-3` and its name is recorded in the ignored `.eventhub-aws-audit.json` file. It includes an SNS topic, a DynamoDB table with TTL on `expires_at`, Lambda with source-restricted invocation permission, a limited execution role, a seven-day log group and an encrypted SQS queue. The queue retains failures for up to 14 days. The Lambda retries failed asynchronous invocations twice and sends exhausted failures to the queue; SNS also has a failure redrive policy. The local notification API -> SNS worker -> Lambda -> DynamoDB flow passed with synthetic data. A deliberately invalid event reached the failure queue and was removed; the retry configuration was restored. The synthetic audit records expire according to TTL. Set up alerts and operational monitoring for persistent errors before production use.

On 19 December 2026, `scripts/aws_audit_smoke.py` again verified the local outbox -> SNS -> Lambda -> DynamoDB path with a synthetic event. The local message was removed and the synthetic audit record remains subject to the configured TTL. This verification does not send email.

To start or renew the local SNS worker and enable new outbox records, run:

```powershell
.\services\orders\.venv\Scripts\python scripts/start_aws_notifications.py
```

This starts the notification API and worker with a one-hour federated session limited to `sns:Publish` on the stack's topic. The temporary credentials are visible to users with Docker access. After expiry, pending events remain in the database for retry; run the command again to renew credentials. A normal `docker compose up` without the SNS override restores the notification API's default, disabled outbox setting. Configure an automatically refreshed IAM role for deployment instead. Stack creation is scripted in `scripts/deploy_aws_audit.py`; its generated resources are managed by CloudFormation. These services and any stored data may incur charges.

SNS and Lambda retry deliveries, so the ledger provides deduplication within its retention window rather than a guarantee of exactly-once delivery. Redaction cannot retract an already published event, and even a pseudonymous ID may remain in the ledger until its expiry. Review this retention against the project's privacy requirements. A separate secure delivery consumer must access current notification state and handle cancellation and redaction before sending email; local Docker hostnames are not reachable from Lambda by default.

Cognito and live email delivery remain unfinished. The optional local email simulator does not contact SES. The disabled SES delivery foundation, its failure handling and prerequisites are described in [email delivery](email-delivery.md). Check the account's applicable credits, region, service limits and billing alerts; eligibility depends on the account and plan. See the [AWS Free Tier FAQ](https://aws.amazon.com/free/free-tier-faqs/) and [Lambda with SNS](https://docs.aws.amazon.com/lambda/latest/dg/with-sns.html).
