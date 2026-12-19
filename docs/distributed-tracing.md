# Distributed tracing

The local Compose setup runs Jaeger at http://127.0.0.1:16686. OpenTelemetry exports spans over OTLP/HTTP to Jaeger. The tracing endpoint is internal to the Compose network; the viewer is bound to localhost. Jaeger uses in-memory storage in this setup, so traces are lost when its container is recreated.

For a new booking, the order API receives or creates a W3C trace context. The booking saga stores the `traceparent` with the order transaction, so the worker can continue the trace after the original HTTP request completes. Worker spans cover saga stages; instrumented HTTP clients and servers propagate context to identity, availability, payment and ticket services. Order event outbox entries store the stage context, and the relay publishes it as a RabbitMQ message header. The notification consumer passes that header to the short-lived notification function, which records a span and propagates context on its HTTP requests. Trace context is metadata, not authentication.

To exercise and verify the path using disposable local data, run from the repository root:

```powershell
$env:EVENTHUB_TRACE_SMOKE='1'
.\services\orders\.venv\Scripts\python scripts\notification_smoke.py
Remove-Item Env:EVENTHUB_TRACE_SMOKE
```

The script checks that one trace includes the order API, booking worker, availability, payment, ticket service, outbox and notification function; it also checks the notification flow. In Jaeger, choose `eventhub-orders`, search recent traces and open a booking trace to inspect its spans. Background stages may appear as siblings because each continues the original request context. Export is batched, so spans can take a few seconds to appear.

Tracing is local development instrumentation, not a complete production observability deployment. Historical sagas created before migration `006` have no saved parent. Scheduled reminder invocations and availability-originated broker messages do not yet preserve the original booking context; cancellation can remain linked to the original booking rather than the separate cancellation request. Dashboard consumers, structured logs, sampling policy, alerts, a metrics collector, retention, access controls, TLS and production-grade privacy controls remain open. Traces may contain resource identifiers in request paths and should not be exposed publicly. The collector is not used as an authorization or billing source.
