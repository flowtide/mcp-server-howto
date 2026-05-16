"""Per-request correlation ID propagated via ContextVar.

The middleware sets request_id_var on each HTTP request and any logger call
within the same asyncio task, including asyncpg/redis call sites, automatically
inherits the value via Python's contextvars.

Background asyncio tasks (asyncio.create_task) copy the context at creation
time. They may carry a stale request_id after the originating request ends.
For long-lived background work, call set_request_id(...) explicitly at task
start, or set to None to make logs request-less.
"""

from contextvars import ContextVar, Token

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def get_request_id() -> str | None:
    return request_id_var.get()


def set_request_id(value: str) -> Token:
    return request_id_var.set(value)


def clear_request_id(token: Token) -> None:
    request_id_var.reset(token)
