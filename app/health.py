"""
app/health.py
/healthz (프로세스 생존) 및 /readyz (의존성 준비 상태) 구현.

실제 연결을 timeout과 함께 점검한다.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from app.settings import settings


async def _check_postgres() -> dict[str, Any]:
    """PostgreSQL 연결을 실제로 확인한다."""
    start = time.perf_counter()
    try:
        import asyncpg
        conn = await asyncio.wait_for(
            asyncpg.connect(settings.audit_db_dsn),
            timeout=3.0,
        )
        await conn.fetchval("SELECT 1")
        await conn.close()
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        return {"name": "audit_db", "status": "healthy", "latency_ms": latency_ms}
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        return {"name": "audit_db", "status": "unhealthy", "latency_ms": latency_ms, "error": str(exc)[:120]}


async def _check_redis() -> dict[str, Any]:
    """Redis 연결을 실제로 확인한다."""
    if not settings.redis_url:
        return {"name": "redis", "status": "skipped", "latency_ms": 0}

    start = time.perf_counter()
    try:
        import redis.asyncio as aioredis
        client = aioredis.from_url(settings.redis_url, socket_connect_timeout=2)
        await asyncio.wait_for(client.ping(), timeout=3.0)
        await client.aclose()
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        return {"name": "redis", "status": "healthy", "latency_ms": latency_ms}
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        return {"name": "redis", "status": "unhealthy", "latency_ms": latency_ms, "error": str(exc)[:120]}


async def readiness_check() -> dict[str, Any]:
    """
    모든 의존성을 병렬로 체크하고 종합 상태를 반환한다.
    
    상태 기준:
    - healthy: 모든 의존성 정상
    - degraded: 비필수 의존성 장애 (Redis 등)
    - unhealthy: 필수 의존성 장애 (audit DB 등)
    """
    # 로컬 환경에서 DB 없이도 서버 기동 가능하도록
    if settings.environment == "local" and not settings.audit_enabled:
        return {
            "status": "healthy",
            "timestamp": datetime.now(UTC).isoformat(),
            "checks": [
                {"name": "audit_db", "status": "skipped", "latency_ms": 0},
                {"name": "redis",    "status": "skipped", "latency_ms": 0},
            ],
        }

    checks = await asyncio.gather(
        _check_postgres(),
        _check_redis(),
        return_exceptions=False,
    )

    statuses = {c["status"] for c in checks}

    # audit_db 장애 → unhealthy
    audit_db_status = next((c["status"] for c in checks if c["name"] == "audit_db"), "unknown")
    if audit_db_status == "unhealthy":
        overall = "unhealthy"
    elif "unhealthy" in statuses:
        overall = "degraded"
    elif "degraded" in statuses:
        overall = "degraded"
    else:
        overall = "healthy"

    return {
        "status": overall,
        "timestamp": datetime.now(UTC).isoformat(),
        "checks": list(checks),
    }
