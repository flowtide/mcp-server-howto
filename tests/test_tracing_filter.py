"""Unit test for TraceContextFilter in logging_config.py."""

import json
import logging
import sys
from io import StringIO


def test_trace_filter_attaches_ids_when_span_active(monkeypatch):
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE = trace._TRACER_PROVIDER_SET_ONCE.__class__()
    trace.set_tracer_provider(TracerProvider())

    from app.logging_config import setup_logging

    setup_logging()
    root = logging.getLogger()

    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    root.handlers[0].stream = buf

    tracer = trace.get_tracer("t")
    with tracer.start_as_current_span("op"):
        logging.getLogger("t").info("inside-span")

    line = [line for line in buf.getvalue().splitlines() if line.strip()][0]
    obj = json.loads(line)
    assert obj["msg"] == "inside-span"
    assert "otelTraceID" in obj and len(obj["otelTraceID"]) == 32
    assert "otelSpanID" in obj and len(obj["otelSpanID"]) == 16


def test_trace_filter_absent_when_no_span(monkeypatch):
    from app.logging_config import setup_logging

    setup_logging()
    root = logging.getLogger()

    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    root.handlers[0].stream = buf

    logging.getLogger("t2").info("outside-span")

    line = [line for line in buf.getvalue().splitlines() if line.strip()][0]
    obj = json.loads(line)
    assert obj["msg"] == "outside-span"
    assert "otelTraceID" not in obj
    assert "otelSpanID" not in obj
