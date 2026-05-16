# mcp-server-howto

MCP 서버를 구축할 때 감사(audit) 로그와 모니터링을 함께 구성해 보는 예제 프로젝트입니다.

이 저장소는 FastMCP 기반 MCP 서버, PostgreSQL 감사 DB, Redis, Prometheus, Grafana를 Docker Compose로 함께 실행할 수 있게 구성되어 있습니다. 목적은 운영용 완제품을 바로 제공하는 것보다, MCP 서버에 감사 추적과 지표 수집을 붙이는 흐름을 직접 확인하는 데 있습니다.

## 빠른 시작

### 1. 요구사항 확인

- Docker 24+
- Docker Compose 2.20+
- Python 3.12+
- uv

### 2. 환경 변수 파일 준비

```bash
cp .env.example .env
```

로컬 Docker Compose 실행은 기본 설정으로 바로 동작하도록 구성되어 있습니다. 값을 바꿔 실험하려면 `.env`와 `docker-compose.yml`의 설정을 함께 확인하세요.

이 프로젝트의 PostgreSQL 컨테이너는 17 버전을 사용합니다. 이전 버전으로 만든 로컬 DB 볼륨이 남아 있으면 기동이 실패할 수 있으니, 실습 데이터를 초기화해도 되는 경우 `docker compose down -v` 후 다시 시작하세요.

### 3. 빌드 전 포트 확인

Docker host에서 사용할 포트가 이미 점유되어 있으면 `docker compose up` 단계에서 실패할 수 있습니다. 빌드 전에 `nc`로 확인합니다.

```bash
for port in 18000 15432 16379 19090 13000; do
  nc -z localhost "$port" \
    && echo "IN USE  : $port" \
    || echo "AVAILABLE: $port"
done
```

모두 `AVAILABLE`로 나오면 다음 단계로 진행합니다. `IN USE`가 있으면 해당 프로세스를 종료하거나 `docker-compose.yml`의 host 포트를 변경하세요.

### 4. 전체 스택 실행

```bash
docker compose up --build -d
```

실행 상태 확인:

```bash
docker compose ps
```

### 5. 기본 동작 확인

```bash
curl http://localhost:18000/healthz
curl http://localhost:18000/readyz
curl http://localhost:18000/metrics | head
```

주요 접속 URL:

| 대상 | URL |
|---|---|
| MCP endpoint | `http://localhost:18000/mcp/` |
| Metrics | `http://localhost:18000/metrics` |
| Prometheus | `http://localhost:19090` |
| Grafana | `http://localhost:13000` |

Grafana 로컬 기본 계정은 `admin` / `Grafana@2024!` 입니다.

### 6. Codex에 MCP 서버 추가

Codex에서 이 프로젝트의 MCP 서버를 사용하려면, 서버가 실행 중인 상태에서 streamable HTTP endpoint를 등록합니다.

```bash
codex mcp add mcp-server-howto --url http://localhost:18000/mcp/
```

등록 확인:

```bash
codex mcp list
codex mcp get mcp-server-howto
```

등록 후에는 Codex 세션을 재시작하는 것이 안전합니다.

등록을 제거하려면:

```bash
codex mcp remove mcp-server-howto
```

### 7. 테스트 실행

Python 의존성을 설치한 뒤 테스트를 실행합니다.

```bash
uv sync --extra dev
uv run pytest
```

또는 이미 필요한 패키지가 설치된 환경이라면:

```bash
python -m pytest
```

### 8. 종료

```bash
docker compose down
```

DB 볼륨까지 초기화하려면:

```bash
docker compose down -v
```

## 이 프로젝트가 보여주는 것

MCP 서버에 운영 단계의 **관측(observability) 세 가지** — 로그(logs) · 지표(metrics) · 트레이스(traces) — 를 단일 호스트 docker compose로 통합해 보여줍니다. 가동된 스택에는 다음이 모두 들어 있습니다.

- **JSON 구조화 로그** + 요청 ID(`X-Request-Id`)가 모든 로그 라인에 자동 주입 → 한 요청의 동선이 식별자 하나로 묶임
- **분산 트레이스**: Starlette / asyncpg / redis 호출이 자동으로 span으로 기록되어 한 요청의 내부 호출이 시각적으로 분해됨
- **로그 ↔ 트레이스 양방향 1-클릭 점프** (Grafana)
- **Loki 기반 알람** 2종(5xx 급증, ERROR rate)이 provisioning으로 자동 등록

목적은 "production-grade 완제품"이 아니라, **각 부품이 어떻게 맞물려 동작하는지를** 코드와 설정으로 직접 볼 수 있게 하는 것입니다. 모든 변경은 spec → plan → PR-by-PR 순서로 문서가 남아 있어, "왜 이렇게 만들었는가"를 따라갈 수 있습니다 (아래 "더 깊이" 표 참고).

## 관측 파이프라인 한 장 요약

```
HTTP 요청
   │
   ▼
[ASGI middleware 스택]
   ├─ OpenTelemetry (외곽): root span 시작 → trace_id/span_id 발급
   └─ RequestId (안쪽): X-Request-Id sanitize/생성 → contextvar.set + 응답 헤더 echo
        │
        ▼
[FastMCP / Starlette 핸들러]
   ├─ asyncpg 쿼리      (OTel asyncpg instrument → child span)
   ├─ redis 명령        (OTel redis  instrument → child span)
   └─ audit_events 기록 (PostgreSQL, request_id 일치)
        │
        ▼
[로그 한 줄 = JSON]   ← Python logger (python-json-logger)
   { ts, level, logger, msg, request_id, otelTraceID, otelSpanID, ... }
        │
        ▼ stdout
[Docker json-file (rotation 50m × 5)]
        │
        ▼
[Alloy 1.x] ──logs──▶ [Loki 3.2] ◀── query ─┐
   │                                         │
   └──traces──▶ [Tempo 2.6]      ◀── query ──┤
                                              │
                            [Grafana 11.x] ◀──┤
                                  ▲           │
                                  └── metrics scrape ── [Prometheus]
                                                              ▲
                                                              └── MCP /metrics
```

## 컴포넌트가 하는 일

| 컴포넌트 | 역할 | 핵심 설정 |
|---|---|---|
| **MCP server** | FastMCP 기반. JSON 로깅 + X-Request-Id + OTel auto-instrument 자동 활성 | `app/main.py` (setup_logging → add_middleware → setup_tracing) |
| **PostgreSQL** | 감사 이벤트 append-only + HMAC hash chain | `sql/001_create_audit_events.sql` |
| **Redis** | readiness · 캐시 예시 | `redis:8-alpine` |
| **Prometheus** | 앱 `/metrics` scrape + 기존 알람 룰 5종 | `config/prometheus.yml`, `config/alert_rules.yml` |
| **Alloy** | 통합 수집기. ① Docker 컨테이너 stdout → Loki, ② OTLP traces → Tempo (batch processor 경유) | `config/alloy/config.alloy` |
| **Loki** | 로그 저장 + LogQL 쿼리. 14일 retention, filesystem | `config/loki/loki-config.yml` |
| **Tempo** | 트레이스 저장 + 검색. 7일 retention, filesystem | `config/tempo/tempo-config.yaml` |
| **Grafana** | 통합 UI: 대시보드(Unified Logs) + 데이터소스(Prometheus/Loki/Tempo) + Loki 기반 알람 2종 | `config/grafana/provisioning/` |

## 한 요청이 어떻게 추적되는가 (구체 예시)

`curl -H "X-Request-Id: demo-1" http://localhost:18000/healthz` 한 번 호출하면 내부에서 다음 일이 일어납니다.

1. **외곽 OTel middleware**: root span 생성 → `otelTraceID` · `otelSpanID` 발급.
2. **안쪽 RequestId middleware**: `demo-1`을 contextvar에 set, 응답 헤더에 echo.
3. **핸들러 본문**: postgres / redis readiness 체크가 OTel 자동 instrument로 child span이 됨.
4. **로그**: 모든 라인이 JSON으로 stdout → Docker json-file → Alloy → Loki. 본문에 `"request_id":"demo-1"`, `"otelTraceID":"<32hex>"`, `"otelSpanID":"<16hex>"` 모두 포함.
5. **트레이스**: OTel SDK가 OTLP/gRPC로 `alloy:4317` → Alloy의 batch processor → `tempo:4317`.
6. **응답**: 헤더 `X-Request-Id: demo-1`로 호출자에게 echo.

그 결과 Grafana(`http://localhost:13000`)에서:
- **Explore → Loki** 에서 `{project="mcp-server-howto"} | json | request_id="demo-1"` → 한 요청의 모든 줄이 시간순으로 노출되고, 각 줄에 `TraceID` 링크가 derived field로 자동 표시.
- **링크 클릭** → **Tempo trace 화면**으로 점프, 내부 span 트리(요청 → postgres readiness → redis readiness)를 시각화.
- **트레이스 화면의 "Logs for this span"** → 다시 Loki 같은 시간대 로그로 자동 쿼리 점프.

## 직접 해보기 (3 시나리오)

### 시나리오 1 — 한 요청의 모든 로그를 한 화면으로 (request_id 추적)

```bash
MARKER="try-$(date +%s)"
curl -sI -H "X-Request-Id: ${MARKER}" http://localhost:18000/healthz | grep -i x-request-id
# Grafana → Dashboards → MCP Server → "Unified Logs"
# → 좌상단 request_id 변수에 ${MARKER} 입력
# → "Request trace" 패널에 시간순으로 그 요청의 모든 줄 노출
```

### 시나리오 2 — 분산 트레이스로 내부 호출 시각화

```bash
# /readyz는 postgres + redis readiness를 호출하므로 자식 span이 생성됨
curl -H "X-Request-Id: trace-demo-1" http://localhost:18000/readyz

# Grafana → Explore → Loki datasource
#   쿼리: {project="mcp-server-howto"} | json | request_id="trace-demo-1"
# → 응답 라인 중 logger="app.*" 라인의 otelTraceID 옆 [TraceID] 링크 클릭
# → Tempo trace 화면: 요청 → readiness 체크 자식 span 트리 표시
```

### 시나리오 3 — 알람이 발생하는 모습

```bash
# 인위적으로 ERROR 로그 폭증 (≥ 5/s × 5분이면 AppErrorLogSpike fire)
for i in $(seq 1 200); do
  docker compose exec -T mcp-server sh -c \
    "echo '{\"ts\":\"$(date -u +%Y-%m-%dT%H:%M:%S.000Z)\",\"level\":\"ERROR\",\"logger\":\"demo\",\"msg\":\"burst_${i}\"}' > /proc/1/fd/2"
  sleep 0.05
done

# Grafana → Alerting → Alert rules → 폴더 "MCP Server"
# → AppErrorLogSpike 항목이 약 5~6분 뒤 Firing 상태로 전환
```

## 더 깊이 — 4 이터레이션의 spec과 plan

관측 파이프라인은 아래 순서로 도입됐고, 각 단계는 의도 · 대안 · 위험을 문서로 남깁니다.

| 단계 | 무엇을 추가했나 | spec | plan |
|---|---|---|---|
| 1차 | Loki + Alloy + Grafana 통합로그 stack | [unified-logging-loki-design](./docs/specs/2026-05-16-unified-logging-loki-design.md) | [unified-logging-loki](./docs/plans/2026-05-16-unified-logging-loki.md) |
| 2A | 앱 JSON 로깅 + X-Request-Id middleware + audit 정렬 + gunicorn JSON access | [app-correlation-logging-design](./docs/specs/2026-05-16-app-correlation-logging-design.md) | [app-correlation-logging](./docs/plans/2026-05-16-app-correlation-logging.md) |
| 2B | Grafana request_id 추적 패널 + LogQL helper 문서화 | [loki-request-trace-design](./docs/specs/2026-05-16-loki-request-trace-design.md) | [loki-request-trace](./docs/plans/2026-05-16-loki-request-trace.md) |
| 2C | Loki 기반 Grafana 알람 (5xx, ERROR rate) | [grafana-alerting-design](./docs/specs/2026-05-16-grafana-alerting-design.md) | [grafana-alerting](./docs/plans/2026-05-16-grafana-alerting.md) |
| 2D | Tempo + OpenTelemetry 분산 트레이싱 + Loki↔Tempo cross-link | [tempo-otel-tracing-design](./docs/specs/2026-05-16-tempo-otel-tracing-design.md) | [tempo-otel-tracing](./docs/plans/2026-05-16-tempo-otel-tracing.md) |

각 spec은 "결정 사항 표 → 컴포넌트 → 인터페이스 → 데이터 흐름 → 에러/엣지 → 테스트 → 롤백 → 위험" 구조를 따릅니다. 운영 가이드 · 장애 드릴은 [DEPLOY_AND_OPS.md](./DEPLOY_AND_OPS.md)의 "통합 로그 (Loki + Alloy)" 섹션에 모여 있습니다.

## 참고 문서

자세한 내용은 아래 문서를 참고하세요.

- [DEPLOY_AND_OPS.md](./DEPLOY_AND_OPS.md): 로컬 실행, 포트, 테스트, 모니터링, 운영 Runbook (통합 로그 · request_id 추적 · 알람 · 분산 트레이싱 가이드 포함)
- [python_mcp_implementation_guide.md](./python_mcp_implementation_guide.md): Python MCP 서버 구현 가이드와 예제 구성 설명
