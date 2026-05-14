"""
tests/test_metrics.py
ASGI 엔드포인트 통합 테스트 (/healthz, /readyz, /metrics).
"""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


class TestHealthEndpoints:
    @pytest.mark.asyncio
    async def test_healthz_returns_200(self, client):
        response = await client.get("/healthz")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"

    @pytest.mark.asyncio
    async def test_readyz_returns_json(self, client):
        response = await client.get("/readyz")
        data = response.json()
        assert "status" in data
        assert "timestamp" in data
        assert "checks" in data

    @pytest.mark.asyncio
    async def test_readyz_has_checks(self, client):
        response = await client.get("/readyz")
        checks = response.json()["checks"]
        check_names = {c["name"] for c in checks}
        assert "audit_db" in check_names or len(checks) > 0


class TestMetricsEndpoint:
    @pytest.mark.asyncio
    async def test_metrics_returns_200(self, client):
        response = await client.get("/metrics")
        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_metrics_contains_mcp_counters(self, client):
        response = await client.get("/metrics")
        text = response.text
        assert "mcp_tool_calls_total" in text
        assert "mcp_audit_events_total" in text
        assert "mcp_tool_latency_seconds" in text
