import json
import logging

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags, set_span_in_context
from opentelemetry.context import attach, detach

from app.logging_config import JsonFormatter


def test_json_log_includes_trace_context_when_present():
    context = SpanContext(trace_id=1, span_id=2, is_remote=False, trace_flags=TraceFlags(1))
    token = attach(set_span_in_context(NonRecordingSpan(context)))
    try:
        record = logging.LogRecord("booking-worker", logging.WARNING, __file__, 1, "Stage %s", ("CHARGE",), None)
        data = json.loads(JsonFormatter().format(record))
        assert data["level"] == "WARNING" and data["message"] == "Stage CHARGE"
        assert data["trace_id"] == "0" * 31 + "1" and data["span_id"] == "0" * 15 + "2"
    finally:
        detach(token)


def test_json_log_omits_missing_trace_context():
    record = logging.LogRecord("booking-worker", logging.INFO, __file__, 1, "Idle", (), None)
    data = json.loads(JsonFormatter().format(record))
    assert "timestamp" in data and "trace_id" not in data and "span_id" not in data
