"""Unit tests for app.middleware.request_id.RequestIdASGIMiddleware."""

import re

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient


UUID_HEX_RE = re.compile(r"^[0-9a-f]{32}$")


def _build_app():
    from app.context import get_request_id
    from app.middleware.request_id import RequestIdASGIMiddleware

    async def show(request: Request) -> Response:
        return JSONResponse({"rid_in_handler": get_request_id()})

    async def boom(request: Request) -> Response:
        raise RuntimeError("intentional 500")

    app = Starlette(
        routes=[Route("/show", show), Route("/boom", boom)],
        debug=False,
    )
    app.add_middleware(RequestIdASGIMiddleware)
    return app


def test_response_has_request_id_when_missing():
    client = TestClient(_build_app())
    r = client.get("/show")
    rid = r.headers["X-Request-Id"]
    assert UUID_HEX_RE.match(rid), f"unexpected rid: {rid!r}"
    assert r.json()["rid_in_handler"] == rid


def test_response_echoes_valid_inbound_header():
    client = TestClient(_build_app())
    r = client.get("/show", headers={"X-Request-Id": "abc-123_X"})
    assert r.headers["X-Request-Id"] == "abc-123_X"
    assert r.json()["rid_in_handler"] == "abc-123_X"


def test_malformed_header_is_regenerated():
    client = TestClient(_build_app())
    r = client.get("/show", headers={"X-Request-Id": "bad value with space"})
    rid = r.headers["X-Request-Id"]
    assert UUID_HEX_RE.match(rid)
    assert rid != "bad value with space"


def test_request_id_header_present_on_500():
    client = TestClient(_build_app(), raise_server_exceptions=False)
    r = client.get("/boom", headers={"X-Request-Id": "trace-500-1"})
    assert r.status_code == 500
    assert r.headers["X-Request-Id"] == "trace-500-1"


def test_contextvar_cleared_between_requests():
    from app.context import get_request_id

    client = TestClient(_build_app())
    r1 = client.get("/show", headers={"X-Request-Id": "first-1"})
    assert r1.json()["rid_in_handler"] == "first-1"
    assert get_request_id() is None
    r2 = client.get("/show", headers={"X-Request-Id": "second-2"})
    assert r2.json()["rid_in_handler"] == "second-2"
    assert get_request_id() is None
