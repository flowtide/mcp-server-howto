# Distributed Tracing 설계 — Tempo + OpenTelemetry (2D)

- 작성일: 2026-05-16 (rev2: REVIEW-2D의 3H/8M/4L 반영)
- 위치: spec 2D (2A/2B/2C 후속, iter2 마지막 large delta)
- 범위: Grafana Tempo + OpenTelemetry로 분산 트레이싱 도입. Starlette/asyncpg/redis auto-instrument + 자체 TraceContextFilter로 로그 trace 키 부착 + Loki↔Tempo cross-link.
- 비범위: production sampling 튜닝, OTel metrics(Prometheus 대체), FastMCP per-tool span instrument, multi-host Tempo, Tempo metrics-generator/serviceMap

## 0. 변경 사유 (rev2)
- OTel 패키지 버전 정렬 사실 정정 (1.x + 0.xb 페어 pin).
- `LoggingInstrumentor(set_logging_format=False)`가 no-op이라는 사실 발견 → 자체 `TraceContextFilter` 사용.
- provider 초기화 vs instrumentor 활성화 멱등성 분리.
- Alloy pipeline에 `otelcol.processor.batch` 추가, exporter 명칭 통일(`otelcol.exporter.otlp` for gRPC).
- 포트 노출 정책 모순 해소 (기본 내부망 only).
- `serviceMap` / `opentelemetry-bootstrap` 제거(비범위).
- 통합 테스트의 fixed sleep → polling 패턴.
- BSP 환경변수 명시.

## 1. 목적과 비목적

### 목적
- 한 HTTP 요청 → 내부 호출(Starlette routing → tool handler → asyncpg query → redis cmd)을 trace로 시각화.
- Grafana Explore: 로그 라인 ↔ trace 양방향 1-클릭 점프.
- `request_id`, `trace_id`, `span_id` 모두 JSON 로그 본문에 노출 → 두 식별자로 모두 검색.

### 비범위
- production sampling 튜닝 (1차 dev는 AlwaysOn).
- FastMCP per-tool 명시적 span (auto만으로 child span은 잡힘).
- OTel metrics export.
- Tempo metrics-generator / spanmetrics / serviceMap.
- Multi-host Tempo.
- `opentelemetry-bootstrap` 자동 install (명시적 dep만 사용).

## 2. 결정
| 항목 | 결정 | 이유 |
|---|---|---|
| Trace backend | Grafana Tempo 2.6.x (monolithic) | LGTM 통일, single binary |
| Storage | local filesystem, 7일 retention | single-host dev |
| Collector | **기존 Alloy 재사용** (OTLP receiver + batch processor + OTLP exporter) | 별도 컨테이너 불필요 |
| App → Collector | OTLP/gRPC (alloy:4317) | 표준 |
| Alloy → Tempo | OTLP/gRPC (tempo:4317) | 표준 |
| Alloy 포트 호스트 노출 | **기본 없음** (내부망 only). 디버깅 옵션은 `127.0.0.1:4317:4317`로 별도 .env 토글 | 외부 노출 보안 위험 회피 |
| OTel 패키지 pin | API/SDK/exporter: `1.41.1`, distro/instrumentation: `0.62b1` (페어) | 1.x ≠ 0.xb는 OTel Python 패키지 컨벤션 (둘이 짝) |
| Instrumentation | 명시 instrumentor 4종: starlette, asyncpg, redis, **logging은 instrumentor 대신 자체 filter** | `LoggingInstrumentor(set_logging_format=False)`는 no-op 위험 (REVIEW-2D H2) |
| trace_id ↔ log 연결 | 자체 `TraceContextFilter`가 `trace.get_current_span().get_span_context()`로 매 LogRecord에 `otelTraceID`/`otelSpanID` 부착 | `LoggingInstrumentor` 의존성 회피, 검증 쉬움 |
| Provider 초기화 | `setup_tracing()` 첫 호출만 TracerProvider/exporter set | 멱등 |
| Instrumentor 활성화 | 각 instrumentor의 `_is_instrumented_by_opentelemetry` 가드 사용 | 재호출 무영향 |
| ASGI middleware 순서 | Starlette `add_middleware` LIFO — **RequestIdASGIMiddleware를 add 한 다음 `StarletteInstrumentor.instrument_app(app)`** → OTel root span이 **외곽**, contextvar reset은 OTel span context 안에서 안전하게 일어남 | request_id를 root span attribute로도 부착 가능 |
| `request_id`를 span attribute로 | OTel custom processor 또는 middleware에서 `current_span.set_attribute("app.request_id", rid)` 추가 | trace UI에서 검색 가능 |
| Sampling | `ParentBased(AlwaysOn)` 기본. env `OTEL_TRACES_SAMPLER=parentbased_traceidratio` + `OTEL_TRACES_SAMPLER_ARG=0.05`로 5% 전환 가능 | dev 부하 낮음 |
| Loki → Tempo 점프 | Loki datasource `derivedFields`로 `otelTraceID` 추출 → Tempo URL | 표준 |
| Tempo → Loki 점프 | Tempo datasource `tracesToLogsV2.customQuery` (필터 흡수). `filterByTraceID` 토글 제거 (customQuery와 중복) | REVIEW-2D M5 |
| serviceMap | **비활성** (별도 spec) | metrics-generator 없으면 빈 화면만 노출 |
| BSP 큐 | `OTEL_BSP_MAX_QUEUE_SIZE=2048`, `OTEL_BSP_EXPORT_TIMEOUT=10000`(ms) 명시 (기본값) | drop 가시화 + 운영자 조정 base |

## 3. 아키텍처

```
HTTP request
   │
   ▼
[Starlette ASGI app]
   │  ┌── add_middleware 순서 ─────────────────────────┐
   │  │ (LIFO: 마지막 add가 최내곽)                       │
   │  │ 1) app.add_middleware(RequestIdASGIMiddleware)    │  → 안쪽 (handler 바로 위)
   │  │ 2) StarletteInstrumentor.instrument_app(app)      │  → 바깥 (root span)
   │  └────────────────────────────────────────────────┘
   │
   ▼  (OTel root span 시작, then RequestId middleware setvar, then handler)
[handler]
   ├─ asyncpg query   (AsyncPGInstrumentor → child span)
   └─ redis cmd       (RedisInstrumentor → child span)
   │
   ▼
[OTLP/gRPC exporter] ──→ alloy:4317
                              │
                              ▼  (otelcol.receiver.otlp → otelcol.processor.batch → otelcol.exporter.otlp)
                          [Alloy]  ──→ tempo:4317
                                            │
                                            ▼
                                       tempo-data (filesystem, 7d)
                                            │
                                  ◀─query──[Grafana datasource: Tempo]
                                            │
                                            ▼  (tracesToLogsV2 customQuery)
                                       [Loki datasource]
                                            ▲  (derivedFields: otelTraceID → tempo)
                                            │
[app JSON logs (otelTraceID, otelSpanID, request_id)]
```

## 4. 컴포넌트 / 파일

### 신규
| 파일 | 역할 |
|---|---|
| `config/tempo/tempo-config.yaml` | monolithic Tempo (filesystem, 7d retention) |
| `app/tracing.py` | `setup_tracing(app)` — TracerProvider, OTLPSpanExporter, BatchSpanProcessor + Starlette/asyncpg/redis instrumentors + `TraceContextFilter` 활성 |
| `config/grafana/provisioning/datasources/tempo.yml` | Tempo datasource provisioning + `tracesToLogsV2.customQuery` |

### 수정
| 파일 | 변경 |
|---|---|
| `docker-compose.yml` | `tempo` 서비스 + `tempo-data` volume. mcp-server에 `OTEL_EXPORTER_OTLP_ENDPOINT=http://alloy:4317` env. **alloy 포트 호스트 노출은 추가하지 않음** |
| `config/alloy/config.alloy` | `otelcol.receiver.otlp` (gRPC 4317 + HTTP 4318) → `otelcol.processor.batch` → `otelcol.exporter.otlp` (tempo:4317). 기존 로그 파이프라인은 그대로 |
| `config/grafana/provisioning/datasources/loki.yml` | `jsonData.derivedFields`로 `otelTraceID` → Tempo URL |
| `pyproject.toml` | OTel 페어 pin (다음 §5.0) |
| `Dockerfile` | `RUN uv pip install --system` 목록에 동일 dep. **`opentelemetry-bootstrap -a install`은 사용 안 함** |
| `app/main.py` | RequestIdASGIMiddleware add 다음에 `setup_tracing(app)` 호출 |
| `app/logging_config.py` | `TraceContextFilter` 핸들러에 추가 등록. format string에 `%(otelTraceID)s %(otelSpanID)s` 키 추가 |
| `DEPLOY_AND_OPS.md` | "### 분산 트레이싱 (2D)" subsection — sampling 조정 / 비활성 / 호스트 디버깅 옵션 / BSP 큐 환경변수 |
| `tests/test_logging_stack.py` | trace 검증 (polling) + cross-link |
| `tests/test_tracing.py` (신규) | unit — setup_tracing 멱등성, TraceContextFilter, LoggingFilter 동작 |

## 5. 인터페이스 핵심

### 5.0 패키지 pin (페어, REVIEW-2D H1)
```toml
"opentelemetry-api==1.41.1",
"opentelemetry-sdk==1.41.1",
"opentelemetry-exporter-otlp-proto-grpc==1.41.1",
"opentelemetry-instrumentation-starlette==0.62b1",
"opentelemetry-instrumentation-asyncpg==0.62b1",
"opentelemetry-instrumentation-redis==0.62b1",
```
(`opentelemetry-distro`는 사용 안 함 — 명시 instrumentor만.)

### 5.1 `app/tracing.py`
```python
"""OpenTelemetry tracing setup.

Two idempotency layers:
- Provider/exporter: set once. If already set, skip provider creation but
  still attempt instrumentor activation (each instrumentor has its own
  _is_instrumented_by_opentelemetry guard).
- Instrumentors: each call is no-op if already instrumented.
"""
import os
import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import (
    Resource, SERVICE_NAME, SERVICE_VERSION, DEPLOYMENT_ENVIRONMENT,
)
from opentelemetry.sdk.trace import TracerProvider, ProxyTracerProvider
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
        endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://alloy:4317")
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
        )
        trace.set_tracer_provider(provider)

    # Each .instrument() is idempotent — internal _is_instrumented_by_opentelemetry guard.
    AsyncPGInstrumentor().instrument()
    RedisInstrumentor().instrument()
    if app is not None:
        StarletteInstrumentor.instrument_app(app)
```

### 5.2 `app/logging_config.py` — TraceContextFilter 추가 (REVIEW-2D H2)
```python
from opentelemetry import trace as ot_trace

class TraceContextFilter(logging.Filter):
    """Attach otelTraceID/otelSpanID from the current OTel span (if any).

    Independent of LoggingInstrumentor (which is no-op when set_logging_format=False).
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

`setup_logging()` 내부:
```python
fmt = UtcMillisJsonFormatter(
    "%(asctime)s %(levelname)s %(name)s %(message)s "
    "%(request_id)s %(otelTraceID)s %(otelSpanID)s",
    rename_fields={
        "asctime": "ts",
        "levelname": "level",
        "name": "logger",
        "message": "msg",
    },
    json_default=str,
)
handler.setFormatter(fmt)
handler.addFilter(RequestIdFilter())
handler.addFilter(TraceContextFilter())   # NEW
```
`UtcMillisJsonFormatter.process_log_record`의 None-strip이 unset trace 키도 제거 → 키 부재.

### 5.3 `app/main.py` 호출 순서 (REVIEW-2D M1)
```python
setup_logging()                              # 2A
# ... Starlette app 생성 ...
app = Starlette(routes=[...], lifespan=lifespan)
app.add_middleware(RequestIdASGIMiddleware)  # 2A — 안쪽(handler 직근)
setup_tracing(app)                            # 2D — 바깥쪽(root span). instrument_app이 OpenTelemetryMiddleware를 add → 최외곽
```
ASGI 호출 순서: `OpenTelemetryMiddleware(root span) → RequestIdMiddleware(contextvar set) → handler → asyncpg/redis child spans`.

Span attribute에 request_id 부착(선택):
```python
# RequestIdASGIMiddleware의 send_wrapper 직전에:
from opentelemetry import trace as ot_trace
span = ot_trace.get_current_span()
if span.is_recording():
    span.set_attribute("app.request_id", rid)
```
(다만 추가 의존성 — 2D 1차에서는 LogRecord로만 연결, span attribute는 2D 후속에서 추가 가능.)

### 5.4 `config/alloy/config.alloy` (REVIEW-2D M2/M4)
기존 로그 파이프라인 다음에 추가:
```alloy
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

### 5.5 `config/tempo/tempo-config.yaml`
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
    block_retention: 168h   # 7d

# WAL is required for ingester durability.
# `local` backend is single-binary/dev only (REVIEW-2D L1).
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

### 5.6 `config/grafana/provisioning/datasources/tempo.yml` (REVIEW-2D M5/M6)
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
        # filterByTraceID 제거 (customQuery에 흡수, M5)
        # serviceMap 제거 (Tempo metrics-generator 미사용, M6 — 별도 spec)
```

### 5.7 `config/grafana/provisioning/datasources/loki.yml` 추가
기존 yaml의 `jsonData` 블록에:
```yaml
      derivedFields:
        - name: TraceID
          # JSON body의 otelTraceID 추출. 32 hex char.
          matcherRegex: '"otelTraceID":\s*"([0-9a-f]{32})"'
          url: '$${__value.raw}'
          datasourceUid: tempo
```

### 5.8 `docker-compose.yml` 추가/수정 (REVIEW-2D M3)
**tempo 신규 서비스**:
```yaml
  tempo:
    image: grafana/tempo:2.6.0
    container_name: tempo
    command: ["-config.file=/etc/tempo/tempo-config.yaml"]
    volumes:
      - ./config/tempo/tempo-config.yaml:/etc/tempo/tempo-config.yaml:ro
      - tempo-data:/var/tempo
    networks: [mcp-net]
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:3200/ready"]
      interval: 10s
      timeout: 3s
      retries: 5
      start_period: 20s
    logging: { driver: json-file, options: { max-size: "50m", max-file: "5" } }
```
`volumes` 섹션에 `tempo-data:` 추가.

**alloy 서비스**: **호스트 포트 노출하지 않음**. 내부망 통신만 (4317/4318은 컨테이너 내부 listen). 호스트 디버깅이 필요한 경우만 다음 옵션을 .env로 토글:
```yaml
    # (선택) 호스트 디버깅 시:
    # ports:
    #   - "127.0.0.1:4317:4317"
    #   - "127.0.0.1:4318:4318"
```

**mcp-server 서비스 env**에 추가:
```yaml
      OTEL_EXPORTER_OTLP_ENDPOINT:    http://alloy:4317
      OTEL_BSP_MAX_QUEUE_SIZE:        "2048"
      OTEL_BSP_EXPORT_TIMEOUT:        "10000"
      OTEL_TRACES_SAMPLER:            parentbased_always_on
```

## 6. 데이터 흐름
1. HTTP `/mcp` (with X-Request-Id).
2. OpenTelemetryMiddleware(외곽): root span 시작 (Starlette route 자동 추출).
3. RequestIdASGIMiddleware(안쪽): contextvar.set(rid). (선택) `current_span.set_attribute("app.request_id", rid)`.
4. handler → asyncpg query → AsyncPGInstrumentor child span. redis cmd → RedisInstrumentor child span.
5. logger.info(...) → RequestIdFilter가 `request_id`, TraceContextFilter가 `otelTraceID`/`otelSpanID` 부착 → JSON 출력에 3개 모두.
6. BatchSpanProcessor → OTLP/gRPC → alloy:4317.
7. Alloy: otlp.receiver → processor.batch → otlp.exporter → tempo:4317.
8. Tempo: trace block storage (filesystem, 7d).
9. Grafana Explore (Loki): 로그 → derived field `TraceID` 링크 → Tempo trace.
10. Grafana Explore (Tempo): trace → "Related logs" → Loki query 자동 실행.

## 7. 에러/엣지케이스
| 상황 | 처리 |
|---|---|
| Alloy down | BatchSpanProcessor 큐 가득 → span drop. OTEL_BSP_MAX_QUEUE_SIZE 환경변수로 조정 가능. drop 가시화는 별도 작업(2D 후속) |
| Tempo down | Alloy `otelcol.exporter.otlp` 내부 큐가 backoff. 장기 다운 시 drop |
| trace_id 없는 로그 (startup) | TraceContextFilter가 span_context.is_valid 체크 → 부재 시 None → process_log_record가 키 제거 |
| FastMCP tool 내부 호출 | StarletteInstrumentor root span 안에서 자동 컨텍스트 상속. tool name attribute 부여는 비범위 |
| sampling 비활성 원할 때 | `OTEL_TRACES_SAMPLER=always_off` |
| Provider가 외부에서 미리 set (예: 테스트) | `_provider_set()` true → provider 생성 skip, instrumentor만 활성화 시도 (각 instrumentor의 멱등 가드가 막음) |

## 8. 테스트

### 8.1 Unit (`tests/test_tracing.py` 신규)
- `setup_tracing(None)` 두 번 호출 → 두 번째도 무중단 (멱등성)
- 호출 후 `trace.get_tracer_provider()`가 `ProxyTracerProvider`가 아님
- TraceContextFilter: tracer로 span 시작 후 logger.info → 캡처된 JSON에 `otelTraceID` (32 hex), `otelSpanID` (16 hex) 키 존재
- TraceContextFilter: span context 없을 때 logger.info → 캡처 JSON에 `otelTraceID` 키 자체 부재

### 8.2 Integration (`tests/test_logging_stack.py` 확장, REVIEW-2D M8)
**`test_tempo_datasource_provisioned`**: GET `/api/datasources/name/Tempo` → 200, type=tempo

**`test_tempo_datasource_healthy`**: GET `/api/datasources/uid/tempo/health` → status OK

**`test_trace_appears_in_tempo`** (polling, no fixed sleep):
1. `marker_rid = f"TRACE_{int(time.time())}"`
2. `httpx.get('/healthz', headers={'X-Request-Id': marker_rid})`
3. **Poll Loki up to 30s** for line matching `request_id=marker_rid` → JSON에서 `otelTraceID` 추출
4. **Poll Tempo up to 60s** for `GET /api/datasources/proxy/uid/tempo/api/traces/<trace_id>` → 200 + spans 배열 ≥ 1
5. 응답 trace의 root span attribute에 `service.name=mcp-server` 확인

**`test_asyncpg_span_present`** (REVIEW-2D L2 회귀 방지):
1. tool handler를 발생시키는 endpoint 호출(`/healthz`는 readiness 안에 redis/postgres 사용)
2. 같은 trace_id로 Tempo trace 조회
3. spans에서 `db.system=postgresql` 또는 `name="SELECT ..."` 형태 span 존재 확인

## 9. 롤백
- `git revert` 4 PR 차례로 (또는 `git reset --hard <pre-2D-tag>`).
- app/main.py에서 setup_tracing 호출 제거 시 OTel SDK 비활성 (다음 boot부터). instrument된 lib들은 process 종료까지 wrap 유지 — 재시작이 필요.
- Tempo/alloy config 변경 되돌리면 Grafana datasource는 broken link. provisioning 파일도 함께 제거.

## 10. 위험
| 위험 | 완화 |
|---|---|
| OTel 패키지 페어 pin 비호환 | 명시 pin (§5.0). uv.lock 함께 commit |
| LoggingInstrumentor 의존 → 미주입 | **사용 안 함**. 자체 TraceContextFilter (§5.2) |
| StarletteInstrumentor의 BaseHTTPMiddleware 의존 | StarletteInstrumentor는 ASGI app 자체 wrap (BaseHTTP 무관) — 2A의 pure ASGI middleware와 충돌 X |
| asyncpg pool 미커버 | AsyncPGInstrumentor가 Connection.* wrap — pool에서 빌린 conn 포함. 회귀 테스트로 고정 (§8.2) |
| Tempo 2.x storage layout | dev 환경 — schema 문제 시 volume 삭제 후 재시작 |
| Alloy OTLP receiver/exporter API River 변경 | plan 실행 시 공식 docs 교차검증. provisioning 오류는 alloy logs 즉시 확인 |
| Loki derivedFields regex가 otelTraceID 필드명에 강결합 (L3) | format string에 키 명시 — schema 테스트 fixture로 32 hex 형식 고정. 키 rename 시 datasource 동시 변경 안내 |
| 트래픽 폭증 시 sampling 100% → 디스크 폭주 | `OTEL_TRACES_SAMPLER=parentbased_traceidratio + ARG=0.05` 전환 안내 (§DEPLOY_AND_OPS) |
| BSP drop 무관측 | 환경변수 명시 (§2). drop 가시화 + 알람은 2D 후속 |
| Tempo 모놀리식 single-binary 한계 | dev/single-host 전제. multi-host는 별도 spec |

## 11. 다음 이터레이션 후보
- FastMCP per-tool 명시적 span (tool name attribute)
- production sampling 정책 (tail-based)
- Tempo metrics-generator / spanmetrics → serviceMap UI 활성화
- audit_events DB row에 trace_id 함께 저장
- BSP drop 가시화 (Prometheus metric 또는 Alloy exporter metrics)
