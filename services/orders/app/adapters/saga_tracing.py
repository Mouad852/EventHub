"""OpenTelemetry tracing adapter for saga stages."""
from contextlib import contextmanager

from opentelemetry import trace
from app.tracing import current_traceparent, parent_context


class OpenTelemetryStages:
    @contextmanager
    def stage(self, stage, traceparent):
        with trace.get_tracer(__name__).start_as_current_span("booking." + stage.lower(), context=parent_context(traceparent)):
            yield current_traceparent()
