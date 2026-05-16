import os
import subprocess
import time

import httpx
import pytest

GRAFANA_URL = "http://localhost:13000"
GRAFANA_AUTH = ("admin", os.environ.get("GRAFANA_ADMIN_PW", "Grafana@2024!"))
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _stack_up() -> bool:
    try:
        r = httpx.get(f"{GRAFANA_URL}/api/health", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _stack_up(),
    reason="docker compose stack not running on localhost:13000",
)


def test_loki_datasource_provisioned():
    r = httpx.get(f"{GRAFANA_URL}/api/datasources/name/Loki", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["type"] == "loki"
    assert body["url"] == "http://loki:3100"


def test_loki_datasource_healthy():
    r = httpx.get(
        f"{GRAFANA_URL}/api/datasources/uid/loki/health", auth=GRAFANA_AUTH
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "OK"


def test_unified_logs_dashboard_present():
    r = httpx.get(
        f"{GRAFANA_URL}/api/dashboards/uid/unified-logs", auth=GRAFANA_AUTH
    )
    assert r.status_code == 200, r.text
    dash = r.json()["dashboard"]
    assert dash["title"] == "Unified Logs"
    assert len(dash["panels"]) == 3


def test_log_lines_reach_loki():
    """Emit to PID 1 stderr (captured by json-file driver) and query Loki."""
    marker = f"SMOKE_LOKI_{int(time.time())}"
    subprocess.run(
        [
            "docker", "compose", "exec", "-T", "mcp-server",
            "sh", "-c", f"echo {marker} > /proc/1/fd/2",
        ],
        check=True,
        cwd=PROJECT_ROOT,
    )
    time.sleep(10)

    end_ns = time.time_ns()
    start_ns = end_ns - 5 * 60 * 1_000_000_000  # 5 min ago

    r = httpx.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
        params={
            "query": f"{{project=\"mcp-server-howto\",service=\"mcp-server\"}} |~ \"{marker}\"",
            "start": str(start_ns),
            "end": str(end_ns),
        },
        auth=GRAFANA_AUTH,
        timeout=10,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    streams = body["data"]["result"]
    found = any(
        marker in line for stream in streams for _ts, line in stream["values"]
    )
    assert found, f"Marker {marker!r} not found in Loki within 10s"
