# Python 기반 MCP 서버 구현 지침서

**문서 목적**: MCP Best Practices의 설계 원칙을 Python 기반 MCP 서버에 적용하고, 운영 환경에서 필요한 Prometheus 지표, Grafana 대시보드/알림, 감사 로그 기능까지 포함한 구현 지침을 제공한다.

**기준일**: 2026-05-14  
**대상 독자**: Python 백엔드 개발자, 플랫폼 엔지니어, 보안/감사 담당자, SRE  
**권장 배포 형태**: `FastMCP + Streamable HTTP + ASGI + Prometheus + Grafana + PostgreSQL 감사 저장소`

---

## 1. 구현 목표

이 구현은 다음 요구사항을 만족해야 한다.

1. MCP 서버는 명확한 단일 책임을 가진다.
2. Python MCP SDK의 `FastMCP`를 사용해 tools, resources, prompts를 제공한다.
3. 프로덕션 HTTP 배포는 Streamable HTTP 기반으로 구성한다.
4. 인증, 권한, 입력 검증, 출력 필터링, 감사 로그를 기본 기능으로 포함한다.
5. Prometheus가 수집할 수 있는 `/metrics` 엔드포인트를 제공한다.
6. Grafana에서 성능, 오류, 보안 이벤트, 감사 이벤트를 관찰할 수 있게 한다.
7. 감사 로그는 Prometheus가 아니라 별도 append-only 저장소에 보관한다.
8. 장애 시 fail-closed, graceful degradation, 명확한 에러 코드를 보장한다.

---

## 2. 권장 아키텍처

```mermaid
flowchart LR
    Client[MCP Client / Agent] --> Gateway[API Gateway or Reverse Proxy]
    Gateway --> App[ASGI App]
    App --> MCP[FastMCP Server]
    
    %% Use simple IDs for nodes with special characters in labels
    App --> MetricsNode[/metrics/]
    App --> HealthNode[/healthz /readyz/]

    MCP --> Tools[Tool Handlers]
    Tools --> AuthZ[Permission Check]
    Tools --> Audit[Audit Writer]
    Tools --> DB[(Business DB)]
    Tools --> Cache[(Redis Cache)]
    Audit --> AuditDB[(PostgreSQL Audit Store)]

    Prometheus[Prometheus] --> MetricsNode
    Grafana[Grafana] --> Prometheus
    Grafana --> AuditDB
```

### 핵심 설계 원칙

| 원칙 | 구현 지침 |
|---|---|
| 단일 책임 | 하나의 MCP 서버는 하나의 도메인만 담당한다. 예: 고객 조회 서버, 문서 검색 서버, 결제 작업 서버. |
| Defense in Depth | 네트워크 제한, OAuth/JWT 인증, 권한 검사, 입력 검증, 출력 마스킹, 감사 로그를 계층화한다. |
| Fail-safe | 권한/검증/외부 의존성 오류는 기본적으로 거부하거나 안전한 응답으로 처리한다. |
| Observable by Default | 모든 tool 호출, 오류, 지연 시간, 감사 이벤트를 지표와 로그로 남긴다. |
| Audit by Design | 민감 작업은 성공/실패 모두 감사 이벤트로 남긴다. 감사 저장소는 수정/삭제를 제한한다. |

---

## 3. 기술 스택

| 영역 | 권장 선택 |
|---|---|
| MCP 서버 | `mcp[cli]`, `FastMCP` |
| ASGI 런타임 | Starlette 또는 FastAPI, Uvicorn/Gunicorn |
| 설정 관리 | `pydantic-settings`, 환경 변수, Secret Manager |
| 지표 | `prometheus-client` |
| 대시보드/알림 | Grafana + Prometheus datasource |
| 감사 저장소 | PostgreSQL append-only table, 또는 SIEM/Loki 병행 |
| 구조화 로그 | `structlog` 또는 JSON logging |
| 캐시 | Redis |
| 테스트 | pytest, pytest-asyncio, httpx, MCP Inspector |

설치 예시:

```bash
uv init mcp-server-howto
cd mcp-server-howto
uv add "mcp[cli]" starlette uvicorn gunicorn pydantic-settings prometheus-client structlog asyncpg redis httpx
uv add --dev pytest pytest-asyncio
```

---

## 4. 프로젝트 구조

```text
mcp-server-howto/
  app/
    __init__.py
    main.py              # ASGI app, /mcp, /metrics, /healthz, /readyz
    mcp_server.py        # FastMCP tools/resources/prompts
    settings.py          # 환경 설정
    metrics.py           # Prometheus metrics 정의
    audit.py             # 감사 이벤트 모델/저장/해시 체인
    security.py          # 인증, 권한, 입력/출력 보안
    errors.py            # 표준 에러 코드
    health.py            # 의존성 health check
    tools/
      customer.py
      document.py
  config/
    prometheus.yml
    alert_rules.yml
    grafana/
      provisioning/
        datasources/prometheus.yml
        dashboards/dashboard-provider.yml
      dashboards/mcp-server-dashboard.json
  sql/
    001_create_audit_events.sql
  tests/
    test_tools.py
    test_audit.py
    test_metrics.py
  Dockerfile
  docker-compose.yml
  pyproject.toml
```

---

## 5. 설정 관리

`app/settings.py`

```python
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MCP_",
        env_file=".env",
        extra="ignore",
    )

    service_name: str = "mcp-server-howto"
    service_version: str = "1.0.0"
    environment: str = "local"

    host: str = "0.0.0.0"
    port: int = 8000

    auth_required: bool = True
    auth_issuer_url: str | None = None
    auth_resource_server_url: str | None = None
    required_scopes: list[str] = Field(default_factory=lambda: ["mcp:user"])

    audit_enabled: bool = True
    audit_db_dsn: str = "postgresql://mcp:mcp@postgres:5432/mcp"
    audit_hmac_secret: str = "replace-me"

    redis_url: str | None = "redis://redis:6379/0"
    external_timeout_seconds: float = 10.0


settings = Settings()
```

운영 원칙:

- 비밀값은 코드, Git, Docker image에 포함하지 않는다.
- 운영 환경에서는 `.env` 대신 Secret Manager, Kubernetes Secret, Vault 등을 사용한다.
- `audit_hmac_secret`은 감사 로그 무결성 검증에 사용되므로 일반 애플리케이션 secret보다 엄격히 관리한다.

---

## 6. MCP 서버 구현

`app/mcp_server.py`

```python
from mcp.server.fastmcp import Context, FastMCP
from app.audit import record_audit_event
from app.metrics import MCP_TOOL_CALLS, MCP_TOOL_LATENCY
from app.security import require_permission, hash_value, redact_output

mcp = FastMCP(
    "mcp-server-howto",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",  # ASGI에서 /mcp에 mount할 때 최종 endpoint를 /mcp/로 만들기 위함
)


@mcp.tool()
async def lookup_customer(customer_id: str, ctx: Context) -> dict:
    """고객 식별자로 고객 요약 정보를 조회한다."""
    tool_name = "lookup_customer"

    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "customer:read")

            # 실제 구현에서는 ctx.request_context.lifespan_context에서 DB pool을 가져온다.
            result = {
                "customer_id": customer_id,
                "name": "홍길동",
                "tier": "gold",
            }

            await record_audit_event(
                ctx=ctx,
                action="customer.lookup",
                resource_type="customer",
                resource_id_hash=hash_value(customer_id),
                outcome="success",
                metadata={"tool": tool_name},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return redact_output(result)

        except PermissionError as exc:
            await record_audit_event(
                ctx=ctx,
                action="customer.lookup",
                resource_type="customer",
                resource_id_hash=hash_value(customer_id),
                outcome="denied",
                reason=str(exc),
                metadata={"tool": tool_name},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except Exception as exc:
            await record_audit_event(
                ctx=ctx,
                action="customer.lookup",
                resource_type="customer",
                resource_id_hash=hash_value(customer_id),
                outcome="error",
                reason=type(exc).__name__,
                metadata={"tool": tool_name},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise
```

구현 규칙:

- tool 이름은 동사 + 명사 형태로 명확하게 작성한다.
- 민감 작업은 반드시 `require_permission()`을 호출한다.
- 입력 원문, 개인정보, access token, session id는 지표 label이나 일반 로그에 넣지 않는다.
- 감사 로그에는 원문 ID 대신 hash 또는 masked value를 사용한다.
- tool 결과는 반환 전에 `redact_output()`을 통과시킨다.

---

## 7. ASGI 앱 구성

`app/main.py`

```python
import contextlib

from prometheus_client import make_asgi_app
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from app.health import readiness_check
from app.mcp_server import mcp


async def healthz(request):
    return JSONResponse({"status": "healthy"})


async def readyz(request):
    status = await readiness_check()
    http_status = 200 if status["status"] in {"healthy", "degraded"} else 503
    return JSONResponse(status, status_code=http_status)


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    # startup: DB pool, Redis client, 외부 client 초기화
    async with mcp.session_manager.run():
        yield
    # shutdown: connection close, flush audit buffer


app = Starlette(
    routes=[
        Route("/healthz", healthz, methods=["GET"]),
        Route("/readyz", readyz, methods=["GET"]),
        Mount("/metrics", app=make_asgi_app()),
        Mount("/mcp", app=mcp.streamable_http_app()),
    ],
    lifespan=lifespan,
)
```

최종 엔드포인트:

| 경로 | 목적 |
|---|---|
| `/mcp/` | MCP Streamable HTTP endpoint |
| `/metrics` | Prometheus scrape endpoint |
| `/healthz` | 프로세스 생존 확인 |
| `/readyz` | DB, Redis, 외부 API 등 의존성 준비 상태 확인 |

---

## 8. 인증과 권한

### 8.1 인증

MCP 서버가 보호 리소스를 제공한다면 token verifier를 구현해 access token을 검증한다. 운영 환경에서는 다음 정보를 검증한다.

- issuer
- audience 또는 resource server URL
- 만료 시간
- 서명
- scope
- client id 또는 subject

구현 위치:

```text
app/security.py
  JwtTokenVerifier
  require_permission
  get_actor_from_context
  redact_output
  hash_value
```

### 8.2 권한 모델

예시:

```python
TOOL_PERMISSIONS = {
    "lookup_customer": {"customer:read"},
    "export_customer": {"customer:export"},
    "update_document": {"document:write"},
}


def require_permission(ctx, required_scope: str) -> None:
    actor = get_actor_from_context(ctx)
    scopes = set(actor.get("scopes", []))

    if required_scope not in scopes:
        raise PermissionError(f"missing required scope: {required_scope}")
```

권한 원칙:

- tool 단위로 최소 권한을 부여한다.
- 읽기, 쓰기, 삭제, export 권한을 분리한다.
- 고위험 tool은 추가 승인, rate limit, 감사 로그 필수 정책을 적용한다.
- 권한 실패도 반드시 감사 이벤트로 기록한다.

---

## 9. Prometheus 지표 설계

`app/metrics.py`

```python
from prometheus_client import Counter, Gauge, Histogram, Info

SERVICE_INFO = Info(
    "mcp_service_info",
    "MCP service build and runtime information",
)

MCP_TOOL_CALLS = Counter(
    "mcp_tool_calls_total",
    "Total MCP tool calls",
    ["tool", "outcome"],
)

MCP_TOOL_LATENCY = Histogram(
    "mcp_tool_latency_seconds",
    "MCP tool execution latency in seconds",
    ["tool"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

MCP_ACTIVE_REQUESTS = Gauge(
    "mcp_active_requests",
    "Number of active MCP requests",
)

MCP_AUDIT_EVENTS = Counter(
    "mcp_audit_events_total",
    "Total audit events emitted by the MCP server",
    ["action", "outcome"],
)

MCP_EXTERNAL_DEPENDENCY_ERRORS = Counter(
    "mcp_external_dependency_errors_total",
    "Errors from external dependencies",
    ["dependency", "error_type"],
)
```

### 지표 label 규칙

허용 label:

- `tool`
- `outcome`
- `dependency`
- `error_type`
- `environment`

금지 label:

- `user_id`
- `email`
- `request_id`
- `session_id`
- `customer_id`
- 원본 IP 주소
- 전체 URL 또는 쿼리 문자열

Prometheus는 time-series 저장소이므로 고카디널리티 label을 사용하면 저장량과 쿼리 비용이 급증한다. 개별 사용자/요청/감사 상세는 Prometheus가 아니라 감사 DB나 로그 시스템에 저장한다.

---

## 10. 감사 기능 설계

### 10.1 감사 이벤트 대상

반드시 기록해야 하는 이벤트:

| 이벤트 | 성공 | 실패 |
|---|---:|---:|
| 인증 시도 | 예 | 예 |
| 권한 검사 | 예 | 예 |
| 민감 데이터 조회 | 예 | 예 |
| 데이터 생성/수정/삭제 | 예 | 예 |
| export/download | 예 | 예 |
| 관리자 설정 변경 | 예 | 예 |
| 외부 API 호출 | 선택 | 예 |
| 입력 검증 실패 | 아니오 | 예 |

### 10.2 감사 이벤트 필드

| 필드 | 설명 |
|---|---|
| `event_id` | UUID |
| `occurred_at` | UTC timestamp |
| `request_id` | MCP request id 또는 서버 생성 trace id |
| `actor_id_hash` | 사용자 또는 client id의 hash |
| `actor_type` | user, service, system |
| `source_ip_hash` | source IP hash. 원문 IP 저장은 규정에 따라 제한 |
| `action` | 예: `customer.lookup`, `document.update` |
| `resource_type` | customer, document, payment 등 |
| `resource_id_hash` | 원본 ID 대신 hash |
| `tool_name` | MCP tool 이름 |
| `outcome` | success, denied, error, validation_failed |
| `reason` | 실패 사유 코드 |
| `metadata` | 민감정보 제거 후 JSON |
| `prev_hash` | 이전 감사 이벤트 hash |
| `event_hash` | 현재 이벤트 무결성 hash |

### 10.3 PostgreSQL 감사 테이블

`sql/001_create_audit_events.sql`

```sql
CREATE TABLE IF NOT EXISTS audit_events (
    id BIGSERIAL PRIMARY KEY,
    event_id UUID NOT NULL UNIQUE,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_id TEXT NOT NULL,
    actor_id_hash TEXT,
    actor_type TEXT NOT NULL DEFAULT 'unknown',
    source_ip_hash TEXT,
    action TEXT NOT NULL,
    resource_type TEXT,
    resource_id_hash TEXT,
    tool_name TEXT,
    outcome TEXT NOT NULL,
    reason TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    prev_hash TEXT,
    event_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_events_occurred_at
    ON audit_events (occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_events_action_outcome
    ON audit_events (action, outcome, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_events_resource
    ON audit_events (resource_type, resource_id_hash, occurred_at DESC);

-- 운영 DB에서는 애플리케이션 계정에 UPDATE/DELETE 권한을 부여하지 않는다.
-- 추가 보호가 필요하면 trigger로 UPDATE/DELETE를 차단한다.
CREATE OR REPLACE FUNCTION prevent_audit_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_no_update ON audit_events;
CREATE TRIGGER audit_no_update
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION prevent_audit_mutation();
```

### 10.4 감사 이벤트 기록 코드

`app/audit.py`

```python
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from app.metrics import MCP_AUDIT_EVENTS
from app.settings import settings


def canonical_json(data: dict[str, Any]) -> bytes:
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


def compute_event_hash(event: dict[str, Any], prev_hash: str | None) -> str:
    payload = {
        **event,
        "prev_hash": prev_hash,
    }
    return hmac.new(
        settings.audit_hmac_secret.encode("utf-8"),
        canonical_json(payload),
        hashlib.sha256,
    ).hexdigest()


def safe_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}

    blocked_keys = {"password", "token", "access_token", "refresh_token", "secret", "api_key"}
    return {
        key: "[REDACTED]" if key.lower() in blocked_keys else value
        for key, value in metadata.items()
    }


async def record_audit_event(
    *,
    ctx,
    action: str,
    outcome: str,
    resource_type: str | None = None,
    resource_id_hash: str | None = None,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    if not settings.audit_enabled:
        return

    request_id = str(getattr(ctx.request_context, "request_id", uuid.uuid4()))
    actor = getattr(ctx.request_context, "actor", {}) or {}

    event = {
        "event_id": str(uuid.uuid4()),
        "occurred_at": datetime.now(UTC).isoformat(),
        "request_id": request_id,
        "actor_id_hash": actor.get("actor_id_hash"),
        "actor_type": actor.get("actor_type", "unknown"),
        "source_ip_hash": actor.get("source_ip_hash"),
        "action": action,
        "resource_type": resource_type,
        "resource_id_hash": resource_id_hash,
        "tool_name": (metadata or {}).get("tool"),
        "outcome": outcome,
        "reason": reason,
        "metadata": safe_metadata(metadata),
    }

    # 실제 구현에서는 DB transaction으로 마지막 prev_hash 조회와 insert를 원자적으로 처리한다.
    prev_hash = None
    event_hash = compute_event_hash(event, prev_hash)

    # await audit_repository.insert({**event, "prev_hash": prev_hash, "event_hash": event_hash})
    MCP_AUDIT_EVENTS.labels(action=action, outcome=outcome).inc()
```

주의:

- Prometheus counter는 감사 이벤트 발생량을 보기 위한 보조 지표일 뿐이다.
- 감사의 원본 기록은 append-only 저장소 또는 SIEM에 저장해야 한다.
- 감사 이벤트 hash chain은 변조 탐지를 돕지만, 단독으로 완전한 부인방지(non-repudiation)를 보장하지 않는다.
- 규정 준수가 필요한 시스템은 WORM storage, 외부 SIEM, 주기적 hash snapshot 보관을 병행한다.

---

## 11. 보안 로깅 정책

구조화 로그 예시:

```json
{
  "event": "mcp_tool_completed",
  "service": "mcp-server-howto",
  "environment": "prod",
  "request_id": "req-...",
  "tool": "lookup_customer",
  "outcome": "success",
  "duration_ms": 42,
  "actor_id_hash": "sha256:..."
}
```

로그 금지 데이터:

- password, token, API key
- 주민등록번호, 여권번호 등 고유 식별정보
- 전체 원문 프롬프트 중 민감정보가 포함될 수 있는 값
- 고객 ID 원문
- 파일 원문 또는 문서 원문

로그와 감사의 차이:

| 구분 | 로그 | 감사 |
|---|---|---|
| 목적 | 디버깅, 운영 분석 | 책임 추적, 보안 조사, 규정 준수 |
| 저장소 | 로그 시스템, Loki, Cloud Logging | append-only DB, SIEM, WORM |
| 보관 기간 | 짧거나 중간 | 정책에 따라 장기 |
| 수정 가능성 | 회전/삭제 가능 | 수정/삭제 제한 |
| 상세 수준 | 운영 중심 | 누가, 언제, 무엇을, 어떤 결과로 수행했는지 중심 |

---

## 12. Prometheus 설정

`config/prometheus.yml`

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s

rule_files:
  - /etc/prometheus/alert_rules.yml

scrape_configs:
  - job_name: "mcp-server"
    metrics_path: /metrics
    static_configs:
      - targets: ["mcp-server:8000"]
        labels:
          service: "mcp-server-howto"
          environment: "prod"
```

---

## 13. Prometheus Alert Rules

`config/alert_rules.yml`

```yaml
groups:
  - name: mcp-server.rules
    rules:
      - alert: MCPHighToolErrorRate
        expr: |
          (
            sum(rate(mcp_tool_calls_total{outcome="error"}[5m]))
            /
            clamp_min(sum(rate(mcp_tool_calls_total[5m])), 1)
          ) > 0.05
        for: 10m
        labels:
          severity: warning
        annotations:
          summary: "MCP tool error rate is high"
          description: "Tool error rate exceeded 5% for 10 minutes."

      - alert: MCPHighP95Latency
        expr: |
          histogram_quantile(
            0.95,
            sum(rate(mcp_tool_latency_seconds_bucket[5m])) by (le, tool)
          ) > 1
        for: 10m
        labels:
          severity: warning
        annotations:
          summary: "MCP tool p95 latency is high"
          description: "At least one tool has p95 latency above 1 second."

      - alert: MCPAuditDeniedSpike
        expr: |
          sum(rate(mcp_audit_events_total{outcome="denied"}[5m])) > 1
        for: 5m
        labels:
          severity: critical
        annotations:
          summary: "MCP denied audit events spiked"
          description: "Permission denied audit events exceeded threshold."

      - alert: MCPMetricsEndpointDown
        expr: up{job="mcp-server"} == 0
        for: 3m
        labels:
          severity: critical
        annotations:
          summary: "MCP server is not scrapeable"
          description: "Prometheus cannot scrape the MCP server metrics endpoint."
```

---

## 14. Grafana 구성

### 14.1 Prometheus datasource provisioning

`config/grafana/provisioning/datasources/prometheus.yml`

```yaml
apiVersion: 1

datasources:
  - name: Prometheus
    uid: prometheus
    type: prometheus
    access: proxy
    url: http://prometheus:9090
    isDefault: true
    editable: false
    jsonData:
      httpMethod: POST
      prometheusType: Prometheus
```

### 14.2 감사 DB datasource 선택

감사 상세 조회를 Grafana에서 직접 수행하려면 PostgreSQL datasource를 추가한다. 단, 운영 보안상 Grafana에는 read-only 계정만 부여한다.

```yaml
apiVersion: 1

datasources:
  - name: AuditDB
    uid: auditdb
    type: postgres
    access: proxy
    url: postgres:5432
    database: mcp_audit
    user: grafana_readonly
    secureJsonData:
      password: ${GRAFANA_AUDIT_DB_PASSWORD}
    jsonData:
      database: mcp_audit
      sslmode: disable
      postgresVersion: 1700
      timescaledb: false
```

Grafana 13 기준으로 AuditDB 대시보드 패널은 `grafana-postgresql-datasource` 타입과 `uid: auditdb`를 사용한다. PostgreSQL datasource의 기본 DB는 top-level `database`와 `jsonData.database`에 모두 지정해 UI 패널과 backend query가 같은 DB를 보도록 한다.

### 14.3 Grafana 대시보드 패널

| 패널 | datasource | PromQL 또는 SQL |
|---|---|---|
| Tool 호출량 | Prometheus | `sum(rate(mcp_tool_calls_total[5m])) by (tool)` |
| Tool 오류율 | Prometheus | `sum(rate(mcp_tool_calls_total{outcome="error"}[5m])) by (tool) / sum(rate(mcp_tool_calls_total[5m])) by (tool)` |
| P95 latency | Prometheus | `histogram_quantile(0.95, sum(rate(mcp_tool_latency_seconds_bucket[5m])) by (le, tool))` |
| 거부된 요청 | Prometheus | `sum(rate(mcp_audit_events_total{outcome="denied"}[5m])) by (action)` |
| 감사 이벤트 추이 | Prometheus | `sum(rate(mcp_audit_events_total[5m])) by (action, outcome)` |
| 최근 감사 이벤트 | AuditDB | `SELECT occurred_at, actor_type, action, resource_type, outcome, reason FROM audit_events ORDER BY occurred_at DESC LIMIT 100` |
| 민감 작업 실패 | AuditDB | `SELECT occurred_at, action, outcome, reason, tool_name FROM audit_events WHERE action IN ('customer.export','document.delete','document.update') AND outcome <> 'success' ORDER BY occurred_at DESC LIMIT 100` |

### 14.4 Grafana 알림 정책

권장 알림:

- tool error rate > 5%, 10분 지속
- p95 latency > 1초, 10분 지속
- permission denied 이벤트 급증
- export/delete 같은 고위험 action 실패 또는 빈도 급증
- Prometheus scrape 실패
- 감사 DB insert 실패

알림 수신 채널:

- Slack 또는 Teams
- PagerDuty/Opsgenie
- 이메일
- 보안 관제 시스템 Webhook

---

## 15. Health Check

`app/health.py`

```python
from datetime import UTC, datetime


async def readiness_check() -> dict:
    checks = []

    # 실제 구현에서는 DB, Redis, 외부 API를 각각 timeout과 함께 점검한다.
    checks.append({"name": "database", "status": "healthy", "latency_ms": 5})
    checks.append({"name": "redis", "status": "healthy", "latency_ms": 2})
    checks.append({"name": "audit_db", "status": "healthy", "latency_ms": 6})

    statuses = {item["status"] for item in checks}
    if "unhealthy" in statuses:
        overall = "unhealthy"
    elif "degraded" in statuses:
        overall = "degraded"
    else:
        overall = "healthy"

    return {
        "status": overall,
        "timestamp": datetime.now(UTC).isoformat(),
        "checks": checks,
    }
```

운영 정책:

- `/healthz`는 프로세스 생존만 확인한다.
- `/readyz`는 DB, Redis, 감사 DB, 외부 API 등 실제 처리 가능성을 확인한다.
- Kubernetes readiness probe는 `/readyz`, liveness probe는 `/healthz`를 사용한다.

---

## 16. Docker Compose 예시

`docker-compose.yml`

```yaml
services:
  mcp-server:
    build: .
    container_name: mcp-server
    environment:
      MCP_ENVIRONMENT: prod
      MCP_AUDIT_DB_DSN: postgresql://mcp:mcp@postgres:5432/mcp
      MCP_REDIS_URL: redis://redis:6379/0
      MCP_AUDIT_HMAC_SECRET: change-this-in-prod
    ports:
      - "18000:8000"
    depends_on:
      - postgres
      - redis

  prometheus:
    image: prom/prometheus:latest
    container_name: prometheus
    volumes:
      - ./config/prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./config/alert_rules.yml:/etc/prometheus/alert_rules.yml:ro
    ports:
      - "19090:9090"
    depends_on:
      - mcp-server

  grafana:
    image: grafana/grafana:latest
    container_name: grafana
    environment:
      GF_SECURITY_ADMIN_USER: admin
      GF_SECURITY_ADMIN_PASSWORD: admin
    volumes:
      - ./config/grafana/provisioning:/etc/grafana/provisioning:ro
      - ./config/grafana/dashboards:/var/lib/grafana/dashboards:ro
    ports:
      - "13000:3000"
    depends_on:
      - prometheus
      - postgres

  postgres:
    image: postgres:17
    container_name: postgres
    environment:
      POSTGRES_USER: mcp
      POSTGRES_PASSWORD: mcp
      POSTGRES_DB: mcp
    ports:
      - "15432:5432"
    volumes:
      - postgres-data:/var/lib/postgresql/data
      - ./sql:/docker-entrypoint-initdb.d:ro

  redis:
    image: redis:8-alpine
    container_name: redis
    ports:
      - "16379:6379"

volumes:
  postgres-data:
```

---

## 17. Dockerfile 예시

`Dockerfile`

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock* ./
RUN uv sync --frozen --no-dev || uv sync --no-dev

COPY app ./app

EXPOSE 8000

CMD ["uv", "run", "gunicorn", "app.main:app", "-k", "uvicorn.workers.UvicornWorker", "--bind", "0.0.0.0:8000", "--workers", "2"]
```

주의:

- Gunicorn multi-worker 환경에서 Prometheus metric을 정확히 합산하려면 `prometheus-client` multiprocess mode를 별도 구성한다.
- 단순 운영 또는 초기 PoC에서는 worker 1개로 시작하고, 부하 테스트 후 multiprocess metric 구성을 추가한다.

---

## 18. 테스트 전략

### 18.1 단위 테스트

- 권한 없는 actor가 tool 호출 시 `PermissionError` 발생
- 권한 실패가 감사 이벤트로 기록되는지 확인
- 민감 키가 감사 metadata에서 제거되는지 확인
- Prometheus counter가 증가하는지 확인
- `redact_output()`이 개인정보를 마스킹하는지 확인

### 18.2 통합 테스트

- `/mcp/` endpoint에 MCP Inspector 또는 client로 연결
- `/metrics`가 Prometheus text exposition을 반환하는지 확인
- `/readyz`가 DB 장애 시 degraded/unhealthy를 반환하는지 확인
- 감사 DB insert 실패 시 tool 처리 정책이 의도와 일치하는지 확인

### 18.3 부하 테스트

측정 항목:

- RPS
- p50, p95, p99 latency
- error rate
- audit insert latency
- DB connection pool 사용률
- Prometheus scrape 성공 여부

목표 예시:

| 항목 | 목표 |
|---|---:|
| p95 latency | 1초 미만 |
| p99 latency | 3초 미만 |
| 정상 오류율 | 0.1% 미만 |
| Prometheus scrape 실패 | 0 |
| 감사 이벤트 누락 | 0 |

---

## 19. 운영 Runbook

### 증상: Grafana에서 tool error rate 급증

1. Grafana에서 오류가 증가한 tool 확인
2. Prometheus query로 `outcome="error"` 비율 확인
3. 애플리케이션 로그에서 동일 request_id 검색
4. AuditDB에서 해당 action의 최근 실패 이벤트 확인
5. 외부 dependency 오류 지표 확인
6. 필요 시 circuit breaker, rate limit, rollback 수행

### 증상: permission denied 급증

1. `mcp_audit_events_total{outcome="denied"}` 급증 action 확인
2. AuditDB에서 actor hash, action, source_ip_hash 패턴 확인
3. 신규 배포 후 scope mapping 변경 여부 확인
4. 공격 징후라면 gateway/IP 정책, 계정 잠금, 토큰 폐기 수행
5. 보안 담당자에게 알림

### 증상: 감사 DB insert 실패

1. DB 연결 상태와 disk 사용량 확인
2. audit repository 오류 로그 확인
3. 실패 시 정책 확인: fail-closed 또는 buffer 후 재시도
4. 규정상 필수 감사 이벤트라면 fail-closed 유지
5. 복구 후 누락 이벤트 보정 가능 여부 검토

---

## 20. 배포 체크리스트

### 보안

- [ ] 인증 필수 설정
- [ ] tool별 권한 scope 정의
- [ ] 민감 tool의 rate limit 설정
- [ ] 입력 검증 및 출력 마스킹 적용
- [ ] CORS origin 운영값 제한
- [ ] Secret이 이미지와 Git에 포함되지 않음

### 관측성

- [ ] `/metrics` scrape 가능
- [ ] `/healthz`, `/readyz` 정상
- [ ] Grafana datasource 연결
- [ ] 핵심 dashboard import
- [ ] alert rule 활성화
- [ ] 로그에 request_id 포함

### 감사

- [ ] 감사 DB append-only 정책 적용
- [ ] 성공/실패 이벤트 모두 기록
- [ ] 권한 실패 기록
- [ ] 민감정보 redaction 확인
- [ ] 감사 hash chain 또는 무결성 검증 적용
- [ ] read-only Grafana 계정 사용
- [ ] 보관 기간과 삭제 정책 문서화

### 운영

- [ ] 부하 테스트 완료
- [ ] 장애 복구 시나리오 테스트
- [ ] runbook 작성
- [ ] 백업/복구 테스트
- [ ] 배포 rollback 절차 확인

---

## 21. 참고 근거

- Model Context Protocol Python SDK: https://github.com/modelcontextprotocol/python-sdk
- MCP Best Practices 문서: https://modelcontextprotocol.info/docs/best-practices/
- Prometheus Python client: https://prometheus.github.io/client_python/
- Prometheus client libraries: https://prometheus.io/docs/instrumenting/clientlibs/
- Prometheus metric and label naming: https://prometheus.io/docs/practices/naming/
- Grafana Prometheus datasource: https://grafana.com/docs/grafana/latest/datasources/prometheus/
- Grafana Alerting: https://grafana.com/docs/grafana/latest/alerting/
- OWASP Logging Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html
- OWASP Top 10 Security Logging and Alerting Failures: https://owasp.org/Top10/2025/A09_2025-Security_Logging_and_Alerting_Failures/
