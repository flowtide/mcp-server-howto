"""Root logger setup using python-json-logger with UTC ms timestamps.

- UtcMillisJsonFormatter produces YYYY-MM-DDTHH:MM:SS.mmmZ timestamps and
  strips None values, notably request_id when the ContextVar is unset.
- RequestIdFilter attaches the current request_id_var value to each record.
- setup_logging() is idempotent. It resets root handlers, attaches one
  StreamHandler(stdout), and silences uvicorn.access so the custom gunicorn
  JSON access logger can own HTTP access logging in a later PR.

CAVEAT: ContextVar values are not automatically copied by loop.run_in_executor
(separate threads). The app does not currently use it.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone
from typing import Any

from pythonjsonlogger.json import JsonFormatter

from app.context import get_request_id


class UtcMillisJsonFormatter(JsonFormatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(record.msecs):03d}Z"

    def process_log_record(self, log_record: dict[str, Any]) -> dict[str, Any]:
        log_record.pop("msecs", None)
        return {key: value for key, value in log_record.items() if value is not None}


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    formatter = UtcMillisJsonFormatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s %(request_id)s",
        rename_fields={
            "asctime": "ts",
            "levelname": "level",
            "name": "logger",
            "message": "msg",
        },
        json_default=str,
    )
    handler.setFormatter(formatter)
    handler.addFilter(RequestIdFilter())
    root.addHandler(handler)
    root.setLevel(level)

    uv_access = logging.getLogger("uvicorn.access")
    uv_access.handlers = []
    uv_access.propagate = False
    uv_access.disabled = True

    for name in ("uvicorn.error", "gunicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
