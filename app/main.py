"""
app/main.py
ASGI 애플리케이션 진입점.

엔드포인트:
  GET  /healthz  프로세스 생존 확인
  GET  /readyz   의존성 준비 상태 확인
  ANY  /metrics  Prometheus scrape endpoint
  ANY  /mcp      MCP Streamable HTTP endpoint
"""

from __future__ import annotations

import contextlib
import logging

from prometheus_client import make_asgi_app
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from app.health import readiness_check
from app.logging_config import setup_logging
from app.middleware.request_id import RequestIdASGIMiddleware
from app.mcp_server import mcp
from app.tracing import setup_tracing

setup_logging()
logger = logging.getLogger(__name__)


# ── 헬스 핸들러 ────────────────────────────────────────────

async def healthz(request):
    """프로세스가 살아있으면 200 반환."""
    return JSONResponse({"status": "healthy"})


async def readyz(request):
    """DB, Redis 등 의존성 준비 상태 반환."""
    status = await readiness_check()
    http_status = 200 if status["status"] in {"healthy", "degraded"} else 503
    return JSONResponse(status, status_code=http_status)


# ── Lifespan ────────────────────────────────────────────────

@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    logger.info("MCP server starting up...")
    async with mcp.session_manager.run():
        logger.info("MCP server ready. Endpoints: /mcp /metrics /healthz /readyz")
        yield
    logger.info("MCP server shut down.")


# ── ASGI 앱 ────────────────────────────────────────────────

# Prometheus는 /metrics/ (trailing slash)로 redirect한다.
# Route()로 직접 노출하면 redirect 없이 처리된다.
_metrics_app = make_asgi_app()


async def metrics(request):
    """Prometheus metrics endpoint (trailing-slash redirect 방지)."""
    scope = dict(request.scope)
    scope["path"] = "/"
    from starlette.responses import Response
    import asyncio
    result = {}

    async def receive():
        return {"type": "http.request", "body": b""}

    chunks = []
    status_code = [200]
    headers_out = [[]]

    async def send(message):
        if message["type"] == "http.response.start":
            status_code[0] = message["status"]
            headers_out[0] = message.get("headers", [])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await _metrics_app(scope, receive, send)
    body = b"".join(chunks)
    return Response(
        content=body,
        status_code=status_code[0],
        headers=dict((k.decode(), v.decode()) for k, v in headers_out[0]),
    )


app = Starlette(
    routes=[
        Route("/healthz", healthz,  methods=["GET"]),
        Route("/readyz",  readyz,   methods=["GET"]),
        Route("/metrics", metrics,  methods=["GET"]),
        Mount("/mcp",     app=mcp.streamable_http_app()),
    ],
    lifespan=lifespan,
)
app.add_middleware(RequestIdASGIMiddleware)
setup_tracing(app)
