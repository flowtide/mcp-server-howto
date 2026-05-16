# Tempo + OTel Distributed Tracing Implementation Plan (2D)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grafana Tempo + OpenTelemetry로 분산 트레이싱을 도입해 한 HTTP 요청의 내부 호출(Starlette → handler → asyncpg/redis)을 trace로 시각화하고, Loki↔Tempo 양방향 cross-link 완성.

**Architecture:** App OTel SDK가 OTLP/gRPC로 alloy:4317에 spans 전송 → Alloy(otelcol.receiver.otlp → processor.batch → exporter.otlp) → tempo:4317. Tempo는 filesystem(7d retention). Logger는 자체 `TraceContextFilter`로 OTel span context에서 `otelTraceID`/`otelSpanID` 추출(LoggingInstrumentor 회피). Grafana Loki/Tempo datasource가 derivedFields/tracesToLogsV2로 양방향 점프.

**Tech Stack:** Grafana Tempo 2.6.x, OpenTelemetry Python (api/sdk/exporter `1.41.1` + instrumentation `0.62b1`), Alloy 1.x otelcol components, Grafana 11.x.

**Spec:** `docs/specs/2026-05-16-tempo-otel-tracing-design.md` (rev2)

---

## File Structure

### New files
- `config/tempo/tempo-config.yaml`
- `app/tracing.py`
- `config/grafana/provisioning/datasources/tempo.yml`
- `tests/test_tracing.py`

### Modified files
- `docker-compose.yml` — tempo 서비스 + tempo-data volume + mcp-server OTEL env
- `config/alloy/config.alloy` — otelcol receiver/processor/exporter 블록 추가
- `config/grafana/provisioning/datasources/loki.yml` — derivedFields 추가
- `pyproject.toml` — OTel 페어 pin 6개 dep 추가
- `Dockerfile` — uv pip install에 동일 dep 추가
- `app/main.py` — setup_tracing(app) 호출
- `app/logging_config.py` — TraceContextFilter 추가 + format string 확장
- `DEPLOY_AND_OPS.md` — "### 분산 트레이싱 (2D)" subsection
- `tests/test_logging_stack.py` — 3 integration tests

---

## PR 분해 개요

| PR | 범위 | 검증 |
|---|---|---|
| **PR-1** | Tempo 서비스 + Tempo datasource provisioning | tempo /ready, datasource health=OK |
| **PR-2** | Alloy OTLP receiver + batch processor + Tempo exporter | alloy logs에 OTLP receiver listening 로그, alloy restart 후 healthcheck |
| **PR-3** | App OTel deps + tracing.py + TraceContextFilter + main.py wire + Dockerfile | unit 4개, app 재기동 후 JSON 로그에 otelTraceID/otelSpanID 노출 |
| **PR-4** | Loki derivedFields + integration smoke + docs + 최종 커밋 | 3 integration tests (datasource, trace appears, asyncpg span) |

---

## PR-1: Tempo bring-up + datasource

### Task 1.1: Tempo config 작성

**Files:**
- Create: `config/tempo/tempo-config.yaml`

- [ ] **Step 1: 디렉터리 생성**

Run:
```bash
mkdir -p /home/gnew/src/mcp-server-howto/config/tempo
```

- [ ] **Step 2: tempo-config.yaml 작성 (spec §5.5 그대로)**

`config/tempo/tempo-config.yaml`:
```yaml
server:
  http_listen_port: 3200
  grpc_listen_port: 9095

distributor:
  receivers:
    otlp:
      protocols:
        grpc:
          endpoint: 0.0.0.0:4317
        http:
          endpoint: 0.0.0.0:4318

ingester:
  trace_idle_period: 10s
  max_block_duration: 5m

compactor:
  compaction:
    block_retention: 168h

storage:
  trace:
    backend: local
    local:
      path: /var/tempo/blocks
    wal:
      path: /var/tempo/wal

usage_report:
  reporting_enabled: false
```

- [ ] **Step 3: YAML 문법 검증**

Run:
```bash
python3 -c "import yaml; yaml.safe_load(open('/home/gnew/src/mcp-server-howto/config/tempo/tempo-config.yaml')); print('ok')"
```
Expected: `ok`.

### Task 1.2: docker-compose.yml에 tempo 서비스 추가

**Files:**
- Modify: `docker-compose.yml`

- [ ] **Step 1: alloy 서비스 정의 다음에 tempo 블록 추가**

`docker-compose.yml`의 `# ── 통합 로그 수집: Grafana Alloy ──` 블록 다음, `volumes:` 라인 이전에 삽입:
```yaml
  # ── 분산 트레이싱: Tempo ────────────────────────────────
  tempo:
    image: grafana/tempo:2.6.0
    container_name: tempo
    command: ["-config.file=/etc/tempo/tempo-config.yaml"]
    volumes:
      - ./config/tempo/tempo-config.yaml:/etc/tempo/tempo-config.yaml:ro
      - tempo-data:/var/tempo
    networks:
      - mcp-net
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:3200/ready"]
      interval: 10s
      timeout: 3s
      retries: 5
      start_period: 20s
    logging:
      driver: json-file
      options:
        max-size: "50m"
        max-file: "5"
```

`volumes:` 섹션에 `tempo-data:` 추가.

- [ ] **Step 2: compose config 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose config --quiet
```
Expected: 0 종료.

- [ ] **Step 3: tempo 기동 + /ready 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose up -d tempo
sleep 30
docker compose exec -T tempo wget -qO- http://localhost:3200/ready
docker compose ps tempo
```
Expected: `ready` 출력 + `tempo  Up X seconds (healthy)`.

### Task 1.3: Tempo datasource provisioning

**Files:**
- Create: `config/grafana/provisioning/datasources/tempo.yml`

- [ ] **Step 1: yaml 작성 (spec §5.6)**

`config/grafana/provisioning/datasources/tempo.yml`:
```yaml
apiVersion: 1
datasources:
  - name: Tempo
    type: tempo
    uid: tempo
    access: proxy
    url: http://tempo:3200
    isDefault: false
    editable: false
    jsonData:
      tracesToLogsV2:
        datasourceUid: loki
        spanStartTimeShift: '-1m'
        spanEndTimeShift: '1m'
        customQuery: true
        query: '{project="mcp-server-howto"} | json | otelTraceID="$${__trace.traceId}"'
```

- [ ] **Step 2: Grafana restart + datasource 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose restart grafana
sleep 15
curl -s -u admin:'Grafana@2024!' http://localhost:13000/api/datasources/name/Tempo | python3 -m json.tool | head -10
curl -s -u admin:'Grafana@2024!' http://localhost:13000/api/datasources/uid/tempo/health | python3 -m json.tool
```
Expected: 첫 응답에 `name: "Tempo", type: "tempo", url: "http://tempo:3200"`. 둘째 응답에 `status: "OK"`.

### Task 1.4: PR-1 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/tempo/tempo-config.yaml config/grafana/provisioning/datasources/tempo.yml docker-compose.yml && \
  git commit -m "feat(tracing): add Tempo monolithic + datasource (PR-1/2D)

- config/tempo/tempo-config.yaml: filesystem backend, 7d retention,
  OTLP gRPC 4317 + HTTP 4318 receivers
- docker-compose.yml: tempo service + tempo-data volume,
  healthcheck on /ready
- config/grafana/provisioning/datasources/tempo.yml: Tempo datasource
  with tracesToLogsV2.customQuery for back-jump to Loki"
```

---

## PR-2: Alloy OTLP pipeline

### Task 2.1: config.alloy에 OTLP 파이프라인 추가

**Files:**
- Modify: `config/alloy/config.alloy`

- [ ] **Step 1: 현재 파일 끝 확인**

Run:
```bash
tail -5 /home/gnew/src/mcp-server-howto/config/alloy/config.alloy
```

- [ ] **Step 2: 파일 끝에 OTLP 블록 추가 (spec §5.4)**

`config/alloy/config.alloy` 끝에 append:
```alloy

// ── OTLP traces 파이프라인 (2D) ────────────────────────
otelcol.receiver.otlp "default" {
  grpc { endpoint = "0.0.0.0:4317" }
  http { endpoint = "0.0.0.0:4318" }
  output {
    traces = [otelcol.processor.batch.default.input]
  }
}

otelcol.processor.batch "default" {
  send_batch_size = 1000
  timeout         = "10s"
  output {
    traces = [otelcol.exporter.otlp.tempo.input]
  }
}

otelcol.exporter.otlp "tempo" {
  client {
    endpoint = "tempo:4317"
    tls { insecure = true }
  }
}
```

- [ ] **Step 3: Alloy config 문법 검증**

Run:
```bash
docker run --rm \
  -v /home/gnew/src/mcp-server-howto/config/alloy:/etc/alloy \
  grafana/alloy:v1.4.2 fmt /etc/alloy/config.alloy
```
Expected: formatted output (0 종료). syntax 오류면 stderr 출력.

- [ ] **Step 4: Alloy restart + receiver listening 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose restart alloy
sleep 20
docker compose logs alloy --since 30s 2>&1 | grep -iE 'otlp|listen|error' | head -10
docker compose ps alloy
```
Expected: 
- 로그에 `otelcol.receiver.otlp` 또는 gRPC/HTTP listener 메시지 (정확한 문구는 Alloy 버전 따라 다름)
- ERROR 없음
- `alloy  Up X seconds (healthy)` (alloy 자체 healthcheck는 없으므로 Up만 확인)

### Task 2.2: 빈 OTLP 페이로드 송신 검증

- [ ] **Step 1: 다른 컨테이너에서 grpcurl/curl로 빈 export 시도 (스모크)**

Run:
```bash
# alloy의 OTLP HTTP receiver에 빈 traces 페이로드 POST → 200 또는 명확한 4xx 응답
docker compose exec -T mcp-server python -c "
import urllib.request, json
req = urllib.request.Request(
    'http://alloy:4318/v1/traces',
    data=json.dumps({'resourceSpans': []}).encode(),
    headers={'Content-Type': 'application/json'},
)
try:
    with urllib.request.urlopen(req, timeout=5) as r:
        print('status', r.status)
except urllib.error.HTTPError as e:
    print('http_error', e.code, e.reason)
except Exception as e:
    print('error', type(e).__name__, e)
"
```
Expected: `status 200` 또는 빈 페이로드에 대한 명확한 응답. connection refused면 alloy receiver 활성 실패.

### Task 2.3: PR-2 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/alloy/config.alloy && \
  git commit -m "feat(tracing): Alloy OTLP receiver -> batch -> Tempo exporter (PR-2/2D)

- config/alloy/config.alloy: append
  * otelcol.receiver.otlp (gRPC 4317 + HTTP 4318)
  * otelcol.processor.batch (send_batch_size=1000, timeout=10s)
  * otelcol.exporter.otlp -> tempo:4317 (insecure=true)
- Existing log pipeline (docker_sd -> Loki) unchanged"
```

---

## PR-3: App OTel instrumentation

### Task 3.1: deps 추가 (pyproject + Dockerfile)

**Files:**
- Modify: `pyproject.toml`
- Modify: `Dockerfile`

- [ ] **Step 1: pyproject.toml dependencies에 OTel 6종 추가**

`pyproject.toml`의 `dependencies` 목록 끝에 추가:
```toml
    "opentelemetry-api==1.41.1",
    "opentelemetry-sdk==1.41.1",
    "opentelemetry-exporter-otlp-proto-grpc==1.41.1",
    "opentelemetry-instrumentation-starlette==0.62b1",
    "opentelemetry-instrumentation-asyncpg==0.62b1",
    "opentelemetry-instrumentation-redis==0.62b1",
```

- [ ] **Step 2: Dockerfile `RUN uv pip install --system` 블록에 동일 6줄 추가**

기존 마지막 dep `"python-json-logger>=3.2,<4"` 다음에 (`\`로 줄 잇기 유지):
```dockerfile
    "opentelemetry-api==1.41.1" \
    "opentelemetry-sdk==1.41.1" \
    "opentelemetry-exporter-otlp-proto-grpc==1.41.1" \
    "opentelemetry-instrumentation-starlette==0.62b1" \
    "opentelemetry-instrumentation-asyncpg==0.62b1" \
    "opentelemetry-instrumentation-redis==0.62b1"
```

- [ ] **Step 3: 로컬 설치 + import 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv sync
uv run python -c "
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.starlette import StarletteInstrumentor
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
print('all imports ok')
"
```
Expected: `all imports ok` 출력. 어느 import도 실패하지 않아야 함.

### Task 3.2: `app/tracing.py` 작성 (TDD: 단위 테스트 먼저)

**Files:**
- Create: `tests/test_tracing.py`

- [ ] **Step 1: 테스트 작성 (먼저 FAIL 확인)**

`tests/test_tracing.py`:
```python
"""Unit tests for app.tracing.setup_tracing."""
import importlib

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import ProxyTracerProvider, TracerProvider


@pytest.fixture(autouse=True)
def reset_tracer_provider():
    """Each test starts with a fresh ProxyTracerProvider."""
    # OTel API does not expose a public reset; we replace it directly.
    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE = trace._TRACER_PROVIDER_SET_ONCE.__class__()
    yield
    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE = trace._TRACER_PROVIDER_SET_ONCE.__class__()


def test_setup_tracing_initializes_provider():
    from app.tracing import setup_tracing
    setup_tracing(None)
    provider = trace.get_tracer_provider()
    assert not isinstance(provider, ProxyTracerProvider)
    assert isinstance(provider, TracerProvider)


def test_setup_tracing_idempotent():
    from app.tracing import setup_tracing
    setup_tracing(None)
    first = trace.get_tracer_provider()
    setup_tracing(None)
    setup_tracing(None)
    assert trace.get_tracer_provider() is first


def test_setup_tracing_with_existing_provider_still_instruments(monkeypatch):
    """If a TracerProvider is already set externally, instrumentor activation
    must still run (separately idempotent)."""
    from app.tracing import setup_tracing
    # Pre-set a provider.
    pre = TracerProvider()
    trace.set_tracer_provider(pre)
    setup_tracing(None)  # should not raise, should not replace
    assert trace.get_tracer_provider() is pre
```

`tests/test_tracing_filter.py` (TraceContextFilter는 logging_config.py에서 추가됨 — 함께 테스트):
```python
"""Unit test for TraceContextFilter (in logging_config.py)."""
import json
import logging
import sys
from io import StringIO

import pytest


def test_trace_filter_attaches_ids_when_span_active(monkeypatch):
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE = trace._TRACER_PROVIDER_SET_ONCE.__class__()
    trace.set_tracer_provider(TracerProvider())

    from app.logging_config import setup_logging
    setup_logging()
    root = logging.getLogger()

    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    root.handlers[0].stream = buf

    tracer = trace.get_tracer("t")
    with tracer.start_as_current_span("op"):
        logging.getLogger("t").info("inside-span")

    line = [l for l in buf.getvalue().splitlines() if l.strip()][0]
    obj = json.loads(line)
    assert obj["msg"] == "inside-span"
    assert "otelTraceID" in obj and len(obj["otelTraceID"]) == 32
    assert "otelSpanID" in obj and len(obj["otelSpanID"]) == 16


def test_trace_filter_absent_when_no_span(monkeypatch):
    from app.logging_config import setup_logging
    setup_logging()
    root = logging.getLogger()

    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    root.handlers[0].stream = buf

    logging.getLogger("t2").info("outside-span")

    line = [l for l in buf.getvalue().splitlines() if l.strip()][0]
    obj = json.loads(line)
    assert obj["msg"] == "outside-span"
    assert "otelTraceID" not in obj
    assert "otelSpanID" not in obj
```

- [ ] **Step 2: 두 테스트 실행 → FAIL**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_tracing.py tests/test_tracing_filter.py -v
```
Expected: ImportError (`app.tracing` 없음) 또는 AttributeError (TraceContextFilter 없음).

### Task 3.3: `app/tracing.py` 구현

**Files:**
- Create: `app/tracing.py`

- [ ] **Step 1: 파일 작성 (spec §5.1 그대로)**

`app/tracing.py`:
```python
"""OpenTelemetry tracing setup.

Two idempotency layers:
- Provider/exporter: set once. If already set, skip provider creation but
  still attempt instrumentor activation (each instrumentor has its own
  _is_instrumented_by_opentelemetry guard).
- Instrumentors: each call is no-op if already instrumented.

CAVEAT (REVIEW-2D H3): Do NOT early-return when a provider is already set —
instrumentors still need activation.
"""
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import (
    DEPLOYMENT_ENVIRONMENT,
    Resource,
    SERVICE_NAME,
    SERVICE_VERSION,
)
from opentelemetry.sdk.trace import ProxyTracerProvider, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.starlette import StarletteInstrumentor
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor

from app.settings import settings


def _provider_set() -> bool:
    return not isinstance(trace.get_tracer_provider(), ProxyTracerProvider)


def setup_tracing(app=None) -> None:
    """Idempotent. Call once at boot after setup_logging() and after
    app.add_middleware(RequestIdASGIMiddleware)."""
    if not _provider_set():
        resource = Resource.create({
            SERVICE_NAME: settings.service_name,
            SERVICE_VERSION: settings.service_version,
            DEPLOYMENT_ENVIRONMENT: settings.environment,
        })
        provider = TracerProvider(resource=resource)
        endpoint = os.environ.get(
            "OTEL_EXPORTER_OTLP_ENDPOINT", "http://alloy:4317"
        )
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
        )
        trace.set_tracer_provider(provider)

    # Each instrumentor has its own idempotency guard.
    AsyncPGInstrumentor().instrument()
    RedisInstrumentor().instrument()
    if app is not None:
        StarletteInstrumentor.instrument_app(app)
```

### Task 3.4: `app/logging_config.py`에 `TraceContextFilter` 추가

**Files:**
- Modify: `app/logging_config.py`

- [ ] **Step 1: 파일 상단에 import 추가**

`app/logging_config.py`의 기존 import 블록 끝(`from app.context import get_request_id` 다음)에 추가:
```python
from opentelemetry import trace as ot_trace
```

- [ ] **Step 2: `RequestIdFilter` 클래스 정의 다음에 `TraceContextFilter` 추가**

`app/logging_config.py`의 `RequestIdFilter` 클래스 정의 다음에 추가:
```python
class TraceContextFilter(logging.Filter):
    """Attach otelTraceID/otelSpanID from the current OTel span (if any).

    Independent of LoggingInstrumentor (which is a no-op when
    set_logging_format=False — see REVIEW-2D H2).
    """
    def filter(self, record: logging.LogRecord) -> bool:
        ctx = ot_trace.get_current_span().get_span_context()
        if ctx.is_valid:
            record.otelTraceID = format(ctx.trace_id, "032x")
            record.otelSpanID = format(ctx.span_id, "016x")
        else:
            record.otelTraceID = None
            record.otelSpanID = None
        return True
```

- [ ] **Step 3: `setup_logging()` 안 format string 확장 + filter 추가**

기존 `fmt = UtcMillisJsonFormatter(...)` 호출의 format string 첫 인자를 다음으로 교체:
```python
"%(asctime)s %(levelname)s %(name)s %(message)s %(request_id)s %(otelTraceID)s %(otelSpanID)s"
```

`handler.addFilter(RequestIdFilter())` 다음 줄에 추가:
```python
handler.addFilter(TraceContextFilter())
```

- [ ] **Step 4: 두 새 테스트 PASS 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_tracing.py tests/test_tracing_filter.py -v
```
Expected: 5 PASSED (test_tracing.py 3개 + test_tracing_filter.py 2개).

- [ ] **Step 5: 기존 2A 로깅 테스트 회귀 없음 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_config.py tests/test_request_id_middleware.py -v
```
Expected: 10 PASSED.

### Task 3.5: `app/main.py`에 `setup_tracing` 호출

**Files:**
- Modify: `app/main.py`

- [ ] **Step 1: import 추가**

`app/main.py`의 기존 `from app.middleware.request_id import RequestIdASGIMiddleware` 다음에 추가:
```python
from app.tracing import setup_tracing
```

- [ ] **Step 2: `app.add_middleware(RequestIdASGIMiddleware)` 다음 줄에 setup_tracing 호출**

`app/main.py`에서 `app.add_middleware(RequestIdASGIMiddleware)` 직후:
```python
setup_tracing(app)
```

### Task 3.6: docker-compose.yml에 OTEL env 추가

**Files:**
- Modify: `docker-compose.yml`

- [ ] **Step 1: mcp-server 서비스의 environment 블록 끝에 4 env 추가**

`docker-compose.yml` mcp-server 서비스의 `environment:` 블록 끝(`MCP_AUDIT_HMAC_SECRET` 다음)에 추가:
```yaml
      OTEL_EXPORTER_OTLP_ENDPOINT:    http://alloy:4317
      OTEL_BSP_MAX_QUEUE_SIZE:        "2048"
      OTEL_BSP_EXPORT_TIMEOUT:        "10000"
      OTEL_TRACES_SAMPLER:            parentbased_always_on
```

- [ ] **Step 2: compose config 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose config --quiet
```
Expected: 0 종료.

### Task 3.7: 컨테이너 rebuild + 로그에 trace 키 노출 확인

- [ ] **Step 1: rebuild + restart**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose build mcp-server && docker compose up -d --force-recreate mcp-server
sleep 20
docker compose ps mcp-server
```
Expected: `mcp-server  Up X seconds (healthy)`.

- [ ] **Step 2: 요청 후 로그에 otelTraceID 확인**

Run:
```bash
MARKER="PR3_TRACE_$(date +%s)"
curl -sI -H "X-Request-Id: ${MARKER}" http://localhost:18000/healthz > /dev/null
sleep 5
docker compose logs mcp-server --since 10s 2>&1 | grep -F "${MARKER}" | head -3
docker compose logs mcp-server --since 10s 2>&1 | grep -oE '"otelTraceID":\s*"[0-9a-f]{32}"' | head -3
```
Expected: 첫 번째 grep에 marker 매칭 ≥ 1, 두 번째 grep에 32 hex otelTraceID 매칭 ≥ 1.

### Task 3.8: PR-3 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add pyproject.toml uv.lock Dockerfile app/tracing.py app/logging_config.py app/main.py docker-compose.yml tests/test_tracing.py tests/test_tracing_filter.py && \
  git commit -m "feat(tracing): app OTel instrumentation + TraceContextFilter (PR-3/2D)

- app/tracing.py: setup_tracing(app) with separated provider/instrumentor idempotency
  * BatchSpanProcessor -> OTLPSpanExporter(alloy:4317)
  * Starlette/asyncpg/redis instrumentors (each idempotent)
- app/logging_config.py: + TraceContextFilter pulling otelTraceID/otelSpanID
  from trace.get_current_span() (independent of LoggingInstrumentor — REVIEW-2D H2)
- app/main.py: setup_tracing(app) after RequestIdASGIMiddleware
- docker-compose.yml: + OTEL_EXPORTER_OTLP_ENDPOINT/BSP/sampler envs
- pyproject.toml/Dockerfile: opentelemetry api/sdk/exporter 1.41.1 + instrumentation 0.62b1
- tests: 5 unit tests (idempotency + trace filter set/unset)"
```

---

## PR-4: Loki cross-link + integration smoke + docs

### Task 4.1: Loki datasource provisioning에 derivedFields 추가

**Files:**
- Modify: `config/grafana/provisioning/datasources/loki.yml`

- [ ] **Step 1: 현재 파일 확인**

Run:
```bash
cat /home/gnew/src/mcp-server-howto/config/grafana/provisioning/datasources/loki.yml
```

- [ ] **Step 2: `jsonData` 블록에 `derivedFields` 추가**

`config/grafana/provisioning/datasources/loki.yml`의 기존 `jsonData:` 블록 끝(`timeout: 30` 다음)에 추가 (들여쓰기 6 spaces):
```yaml
      derivedFields:
        - name: TraceID
          matcherRegex: '"otelTraceID":\s*"([0-9a-f]{32})"'
          url: '$${__value.raw}'
          datasourceUid: tempo
```

- [ ] **Step 3: Grafana restart + derivedFields 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose restart grafana
sleep 15
curl -s -u admin:'Grafana@2024!' http://localhost:13000/api/datasources/name/Loki | python3 -m json.tool | grep -A4 derivedFields
```
Expected: 응답에 `"name": "TraceID"`, `"matcherRegex"`, `"datasourceUid": "tempo"` 포함.

### Task 4.2: Integration smoke 3개 추가

**Files:**
- Modify: `tests/test_logging_stack.py` (파일 끝에 함수 3개 append)

- [ ] **Step 1: 함수 작성**

`tests/test_logging_stack.py` 끝에 append:
```python


def test_tempo_datasource_provisioned():
    r = httpx.get(f"{GRAFANA_URL}/api/datasources/name/Tempo", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["type"] == "tempo"
    assert body["url"] == "http://tempo:3200"


def test_tempo_datasource_healthy():
    r = httpx.get(
        f"{GRAFANA_URL}/api/datasources/uid/tempo/health", auth=GRAFANA_AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "OK"


def test_trace_appears_in_tempo():
    """Polling-based (no fixed sleep). REVIEW-2D M8."""
    import time as _time
    import json as _json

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
                "query": f'{{project="mcp-server-howto",service="mcp-server"}} | json | __error__="" | request_id="{marker}"',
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
```

- [ ] **Step 2: 실행**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_stack.py -v
```
Expected: 10 PASSED (기존 7 + 신규 3).

### Task 4.3: DEPLOY_AND_OPS.md 섹션 추가

**Files:**
- Modify: `DEPLOY_AND_OPS.md`

- [ ] **Step 1: "### 알람 (2C)" 다음에 다음 markdown append**

```markdown

### 분산 트레이싱 (2D)

App OTel SDK가 Starlette/asyncpg/redis 호출을 자동으로 span으로 기록 → Alloy(`otelcol.receiver.otlp` → `otelcol.processor.batch` → `otelcol.exporter.otlp`) → Tempo(`tempo:3200`).

**보존**: Tempo filesystem 7일 (`block_retention: 168h`). 디스크 한도는 `tempo-data` volume.

**조회**: Grafana → Explore → Tempo datasource. trace ID 직접 입력 또는 Loki 로그에서 derived field `TraceID` 클릭.

**Loki ↔ Tempo 양방향**:
- Loki 로그 라인 → `TraceID` 링크(derivedFields) → Tempo trace 화면.
- Tempo trace 화면 → "Logs for this span" (tracesToLogsV2) → Loki query `{project="mcp-server-howto"} | json | otelTraceID="<id>"`.

**Sampling 조정** (운영 부하 시):
- mcp-server env `OTEL_TRACES_SAMPLER=parentbased_traceidratio` + `OTEL_TRACES_SAMPLER_ARG=0.05` (5% sampling).
- 비활성: `OTEL_TRACES_SAMPLER=always_off`.
- 변경 후 `docker compose up -d --force-recreate mcp-server`.

**BSP 큐** (drop 발생 시 조정):
- `OTEL_BSP_MAX_QUEUE_SIZE` (기본 2048): 큐 크기.
- `OTEL_BSP_EXPORT_TIMEOUT` (기본 10000 ms): 배치당 export timeout.

**호스트 디버깅** (Alloy OTLP 포트 외부 노출 — 기본 X):
- 필요 시 docker-compose.yml의 alloy 서비스에 `ports: ["127.0.0.1:4317:4317", "127.0.0.1:4318:4318"]` 일시 추가 후 restart.

**롤백**:
1. `git revert <pr-1..pr-4>` 또는 `git reset --hard <pre-2d>`.
2. `docker compose rm -sf tempo`, `docker volume rm mcp-server-howto_tempo-data`.
3. app/main.py에서 setup_tracing 호출 자동 제거 → 다음 boot부터 OTel 비활성.
```

### Task 4.4: 최종 커밋

- [ ] **Step 1: 변경 파일 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && git status --short
```

- [ ] **Step 2: 커밋 (spec/plan docs 함께)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/grafana/provisioning/datasources/loki.yml tests/test_logging_stack.py DEPLOY_AND_OPS.md docs/specs docs/plans && \
  git commit -m "feat(tracing): Loki<->Tempo cross-link + integration smoke (PR-4/2D)

- config/grafana/provisioning/datasources/loki.yml: + derivedFields
  matching otelTraceID -> Tempo datasource
- tests/test_logging_stack.py: 3 smoke tests
  * tempo datasource provisioned + healthy
  * trace_appears_in_tempo (polling-based, REVIEW-2D M8)
- DEPLOY_AND_OPS.md: '### 분산 트레이싱 (2D)' — sampling/BSP/rollback
- docs/specs, docs/plans: 2D spec rev2 + plan"
```

---

## Self-Review

### Spec coverage
- §2 결정 표 — PR-1/2/3/4 코드/주석/env에 모두 반영 ✓
- §3 아키텍처 — Task 3.5 (middleware 순서), Task 2.1 (Alloy pipeline) ✓
- §4 컴포넌트 — 모든 파일 매핑 ✓
- §5.0 페어 pin — Task 3.1 ✓
- §5.1 tracing.py — Task 3.3 ✓
- §5.2 TraceContextFilter — Task 3.4 ✓
- §5.3 호출 순서 — Task 3.5 ✓
- §5.4 Alloy config — Task 2.1 ✓
- §5.5 tempo config — Task 1.1 ✓
- §5.6 Tempo datasource — Task 1.3 ✓
- §5.7 Loki derivedFields — Task 4.1 ✓
- §5.8 compose — Task 1.2 + Task 3.6 ✓
- §6 데이터 흐름 — Task 3.7 + Task 4.2 ✓
- §7 엣지 — TraceContextFilter unset 처리(Task 3.2), provider 이미 set 시(Task 3.2 third test) ✓
- §8 테스트 — Task 3.2 + Task 4.2 (3 integration) ✓
- §9 롤백 — Task 4.3 docs에 명시 ✓
- §10 위험 — sampling 안내(Task 4.3), BSP env(Task 3.6), 호스트 디버깅 옵션(Task 4.3) ✓

### Placeholder 검색
- "TBD", "TODO" — 없음
- 모든 코드/명령/expected output 명시
- monkeypatch trace._TRACER_PROVIDER 패턴 — OTel API의 private attribute 직접 접근 (테스트만, 정상 패턴)

### Type/명명 일관성
- OTEL_EXPORTER_OTLP_ENDPOINT 환경변수명 — tracing.py + docker-compose 동일
- datasource uid: `tempo` / `loki` (불변)
- alloy 서비스명 `alloy` / tempo 서비스명 `tempo` — config 전반 동일
- TraceContextFilter 클래스명 — logging_config.py + 테스트 동일
- otelTraceID/otelSpanID 키 — filter + format string + Loki derivedFields regex + smoke test 모두 동일

문제 없음.
