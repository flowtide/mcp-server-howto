"""Gunicorn custom access logger that emits JSON lines with request_id.

The default access logger uses a plain Apache-style format. This logger emits
the same JSON shape as app logs so Loki can parse and filter both streams
uniformly. request_id is pulled from the response X-Request-Id header set by
RequestIdASGIMiddleware, with an inbound header fallback.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from gunicorn import glogging

from app.context import get_request_id


def _utc_iso_ms() -> str:
    now = datetime.now(tz=timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _extract_request_id(resp: Any, environ: dict[str, Any]) -> str | None:
    headers = getattr(resp, "headers", None)
    if headers:
        for key, value in headers:
            if isinstance(key, bytes):
                key = key.decode("latin-1")
            if str(key).lower() == "x-request-id":
                if isinstance(value, bytes):
                    value = value.decode("latin-1")
                return str(value)
    return environ.get("HTTP_X_REQUEST_ID")


def _status_code(resp: Any) -> int:
    try:
        return int(str(getattr(resp, "status", "0")).split()[0])
    except (TypeError, ValueError):
        return int(getattr(resp, "status_code", 0) or 0)


class JsonAccessLogger(glogging.Logger):
    def setup(self, cfg: Any) -> None:
        super().setup(cfg)
        for handler in list(self.access_log.handlers):
            self.access_log.removeHandler(handler)
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonAccessFormatter())
        self.access_log.addHandler(handler)
        self.access_log.propagate = False
        self.access_log.setLevel(logging.INFO)

    def access(
        self, resp: Any, req: Any, environ: dict[str, Any], request_time: Any
    ) -> None:
        payload: dict[str, Any] = {
            "ts": _utc_iso_ms(),
            "level": "INFO",
            "logger": "gunicorn.access",
            "method": req.method,
            "path": environ.get("RAW_URI", req.path),
            "status": _status_code(resp),
            "duration_ms": int(request_time.total_seconds() * 1000),
            "bytes": getattr(resp, "sent", 0),
        }
        request_id = _extract_request_id(resp, environ)
        if request_id:
            payload["request_id"] = request_id

        self.access_log.info(json.dumps(payload, default=str))


class JsonAccessFormatter(logging.Formatter):
    """Format UvicornWorker access records as gunicorn.access JSON lines."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if message.lstrip().startswith("{"):
            return message

        client_addr = method = path = http_version = None
        status: int | None = None
        if isinstance(record.args, tuple) and len(record.args) >= 5:
            client_addr, method, path, http_version, raw_status = record.args[:5]
            try:
                status = int(raw_status)
            except (TypeError, ValueError):
                status = None

        payload: dict[str, Any] = {
            "ts": _utc_iso_ms(),
            "level": "INFO",
            "logger": "gunicorn.access",
        }
        if client_addr is not None:
            payload["client_addr"] = client_addr
        if method is not None:
            payload["method"] = method
        if path is not None:
            payload["path"] = path
        if http_version is not None:
            payload["http_version"] = http_version
        if status is not None:
            payload["status"] = status

        request_id = get_request_id()
        if request_id:
            payload["request_id"] = request_id

        return json.dumps(payload, default=str)
