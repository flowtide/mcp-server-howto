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
    r = httpx.get(f"{GRAFANA_URL}/api/dashboards/uid/unified-logs", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    dash = r.json()["dashboard"]
    assert dash["title"] == "Unified Logs"
    assert len(dash["panels"]) == 4
    titles = {p["title"] for p in dash["panels"]}
    assert "Request trace" in titles, f"Request trace panel missing. got: {titles}"
    var_names = {v["name"] for v in dash["templating"]["list"]}
    assert "request_id" in var_names, f"request_id variable missing. got: {var_names}"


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


def test_request_id_cross_service_join():
    """Marker request_id appears in BOTH app log and gunicorn.access log."""
    import time as _time
    marker = f"REQ_2A_{int(_time.time())}"

    # Hit /healthz with the marker
    r = httpx.get(
        "http://localhost:18000/healthz",
        headers={"X-Request-Id": marker},
        timeout=5,
    )
    assert r.status_code == 200
    assert r.headers.get("X-Request-Id") == marker

    _time.sleep(10)  # let Alloy push to Loki

    end_ns = _time.time_ns()
    start_ns = end_ns - 5 * 60 * 1_000_000_000

    resp = httpx.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
        params={
            "query": (
                f'{{project="mcp-server-howto",service="mcp-server"}} '
                f'| json | __error__="" | request_id="{marker}"'
            ),
            "start": str(start_ns),
            "end": str(end_ns),
        },
        auth=GRAFANA_AUTH,
        timeout=10,
    )
    assert resp.status_code == 200, resp.text
    streams = resp.json()["data"]["result"]
    loggers_seen = set()
    for stream in streams:
        for _ts, line in stream["values"]:
            try:
                obj = __import__("json").loads(line)
            except Exception:
                continue
            if obj.get("request_id") == marker:
                loggers_seen.add(obj.get("logger", ""))
    assert "gunicorn.access" in loggers_seen, (
        f"gunicorn.access missing. saw: {loggers_seen}"
    )
    # any app.* logger or uvicorn.error counts as "app side"
    app_seen = any(
        lg.startswith("app.") or lg == "uvicorn.error" or lg == "root"
        for lg in loggers_seen
    )
    assert app_seen, f"no app-side log line matched. saw: {loggers_seen}"


def test_alert_rules_provisioned():
    """Grafana provisioning API exposes both Loki alert rules."""
    r = httpx.get(
        f"{GRAFANA_URL}/api/v1/provisioning/alert-rules",
        auth=GRAFANA_AUTH,
        timeout=10,
    )
    assert r.status_code == 200, r.text
    uids = {rule["uid"] for rule in r.json()}
    assert "mcp-http-5xx-spike" in uids, f"missing 5xx rule. got: {uids}"
    assert "mcp-app-error-log-spike" in uids, f"missing app error rule. got: {uids}"


def test_alert_contact_point_provisioned():
    """default-email contact point is registered."""
    r = httpx.get(
        f"{GRAFANA_URL}/api/v1/provisioning/contact-points",
        auth=GRAFANA_AUTH,
        timeout=10,
    )
    assert r.status_code == 200, r.text
    names = {cp["name"] for cp in r.json()}
    assert "default-email" in names, f"missing contact point. got: {names}"


def test_tempo_datasource_provisioned():
    r = httpx.get(f"{GRAFANA_URL}/api/datasources/name/Tempo", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["type"] == "tempo"
    assert body["url"] == "http://tempo:3200"


def test_tempo_datasource_healthy():
    r = httpx.get(
        f"{GRAFANA_URL}/api/datasources/uid/tempo/health",
        auth=GRAFANA_AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "OK"


def test_trace_appears_in_tempo():
    """Polling-based (no fixed sleep). REVIEW-2D M8."""
    import json as _json
    import time as _time

    marker = f"TRACE_{int(_time.time())}"
    r = httpx.get(
        "http://localhost:18000/healthz",
        headers={"X-Request-Id": marker},
        timeout=5,
    )
    assert r.status_code == 200

    # Poll Loki up to 30s for our log line with the marker -> extract otelTraceID.
    trace_id = None
    deadline = _time.time() + 30
    while _time.time() < deadline:
        end_ns = _time.time_ns()
        start_ns = end_ns - 5 * 60 * 1_000_000_000
        resp = httpx.get(
            f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
            params={
                "query": (
                    f'{{project="mcp-server-howto",service="mcp-server"}} '
                    f'| json | __error__="" | request_id="{marker}"'
                ),
                "start": str(start_ns),
                "end": str(end_ns),
            },
            auth=GRAFANA_AUTH,
            timeout=10,
        )
        if resp.status_code == 200:
            for stream in resp.json()["data"]["result"]:
                for _ts, line in stream["values"]:
                    try:
                        obj = _json.loads(line)
                    except Exception:
                        continue
                    if obj.get("request_id") == marker and obj.get("otelTraceID"):
                        trace_id = obj["otelTraceID"]
                        break
                if trace_id:
                    break
        if trace_id:
            break
        _time.sleep(2)
    assert trace_id, f"otelTraceID not found in Loki for marker={marker}"

    # Poll Tempo up to 60s for the trace.
    deadline = _time.time() + 60
    last_status = None
    while _time.time() < deadline:
        resp = httpx.get(
            f"{GRAFANA_URL}/api/datasources/proxy/uid/tempo/api/traces/{trace_id}",
            auth=GRAFANA_AUTH,
            timeout=10,
        )
        last_status = resp.status_code
        if resp.status_code == 200:
            body = resp.json()
            batches = body.get("batches") or body.get("resourceSpans") or []
            assert len(batches) >= 1, f"trace has no batches: {body}"
            return
        _time.sleep(3)
    raise AssertionError(
        f"trace {trace_id} not found in Tempo within 60s. last_status={last_status}"
    )
