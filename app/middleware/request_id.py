"""Pure ASGI middleware that injects an X-Request-Id correlation header.

Inbound X-Request-Id is accepted only if it matches
^[A-Za-z0-9_-]{1,64}$ to prevent log injection. Otherwise a fresh
uuid4().hex is generated.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from app.context import request_id_var

HEADER_BYTES = b"x-request-id"
PATTERN = re.compile(rb"^[A-Za-z0-9_-]{1,64}$")

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

logger = logging.getLogger(__name__)


class RequestIdASGIMiddleware:
    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rid_bytes = _request_id_from_scope(scope)
        rid = rid_bytes.decode("ascii")
        token = request_id_var.set(rid)
        response_started = False
        status_code: int | None = None

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message["status"])
                message["headers"] = _inject_header(
                    message.get("headers") or [], rid_bytes
                )
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
            logger.info(
                "HTTP request completed",
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status": status_code,
                },
            )
        except Exception:
            if response_started:
                raise
            logger.exception("Unhandled exception while processing request")
            await send(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [
                        (b"content-length", b"21"),
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (HEADER_BYTES, rid_bytes),
                    ],
                }
            )
            await send(
                {
                    "type": "http.response.body",
                    "body": b"Internal Server Error",
                }
            )
        finally:
            request_id_var.reset(token)


def _request_id_from_scope(scope: Scope) -> bytes:
    for name, value in scope.get("headers", []) or []:
        if name.lower() == HEADER_BYTES and PATTERN.fullmatch(value):
            return value
    return uuid.uuid4().hex.encode("ascii")


def _inject_header(
    headers: list[tuple[bytes, bytes]], rid_bytes: bytes
) -> list[tuple[bytes, bytes]]:
    filtered = [(key, value) for key, value in headers if key.lower() != HEADER_BYTES]
    filtered.append((HEADER_BYTES, rid_bytes))
    return filtered
