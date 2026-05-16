"""Unit tests for app.logging_config."""

import json
import logging
import re
from contextlib import contextmanager
from io import StringIO


TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@contextmanager
def capture_root_stdout(monkeypatch):
    """Replace root handler stream with a StringIO and yield it."""
    import sys

    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    yield buf


def _parse_lines(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_setup_logging_emits_json_with_ts(monkeypatch):
    from app.logging_config import setup_logging

    setup_logging("INFO")
    root = logging.getLogger()

    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        logging.getLogger("t").info("hello", extra={"k": "v"})
    lines = _parse_lines(buf.getvalue())
    assert len(lines) == 1
    obj = lines[0]
    assert obj["msg"] == "hello"
    assert obj["level"] == "INFO"
    assert obj["logger"] == "t"
    assert obj["k"] == "v"
    assert TS_RE.match(obj["ts"]), f"bad ts: {obj['ts']!r}"


def test_setup_logging_idempotent():
    from app.logging_config import setup_logging

    setup_logging()
    setup_logging()
    setup_logging()
    root = logging.getLogger()
    assert len(root.handlers) == 1


def test_request_id_present_when_set(monkeypatch):
    from app.context import clear_request_id, set_request_id
    from app.logging_config import setup_logging

    setup_logging()
    root = logging.getLogger()
    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        token = set_request_id("req-test-1")
        try:
            logging.getLogger("t2").info("hi")
        finally:
            clear_request_id(token)
    obj = _parse_lines(buf.getvalue())[0]
    assert obj["request_id"] == "req-test-1"


def test_request_id_key_absent_when_unset(monkeypatch):
    from app.logging_config import setup_logging

    setup_logging()
    root = logging.getLogger()
    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        logging.getLogger("t3").info("hi")
    obj = _parse_lines(buf.getvalue())[0]
    assert "request_id" not in obj, f"unexpected request_id field: {obj}"


def test_logger_exception_keeps_single_line(monkeypatch):
    from app.logging_config import setup_logging

    setup_logging()
    root = logging.getLogger()
    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            logging.getLogger("t4").exception("caught")
    lines = [line for line in buf.getvalue().splitlines() if line.strip()]
    assert len(lines) == 1
    obj = json.loads(lines[0])
    assert obj["msg"] == "caught"
    assert "exc_info" in obj
    assert "RuntimeError" in obj["exc_info"]
    assert "boom" in obj["exc_info"]
