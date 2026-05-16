# MCP 서버 배포 및 운영 매뉴얼

**버전**: 1.0.0  
**기준일**: 2026-05-14  
**대상**: 백엔드 개발자, 플랫폼 엔지니어, SRE

---

## 목차

1. [사전 요구사항](#1-사전-요구사항)
2. [포트 및 접속 정보](#2-포트-및-접속-정보)
3. [로컬 개발 환경 시작 (5분 퀵스타트)](#3-로컬-개발-환경-시작-5분-퀵스타트)
4. [환경 변수 설정](#4-환경-변수-설정)
5. [MCP 도구 테스트 방법](#5-mcp-도구-테스트-방법)
6. [배포 절차](#6-배포-절차)
7. [모니터링 설정](#7-모니터링-설정)
8. [운영 Runbook](#8-운영-runbook)
9. [배포 체크리스트](#9-배포-체크리스트)
10. [트러블슈팅](#10-트러블슈팅)

---

## 1. 사전 요구사항

| 도구 | 버전 | 용도 |
|---|---|---|
| Docker | 24+ | 컨테이너 실행 |
| Docker Compose | 2.20+ | 멀티 서비스 오케스트레이션 |
| Python | 3.12+ | 로컬 개발 및 테스트 |
| uv | 최신 | Python 패키지 관리 |
| curl 또는 httpx | — | API 테스트 |

설치 확인:

```bash
docker --version           # Docker version 24.x.x
docker compose version     # Docker Compose version v2.x.x
python --version           # Python 3.12.x
```

---

## 2. 포트 및 접속 정보

### 서비스 포트 맵

아래 포트는 Docker host에서 접근하는 포트입니다. 컨테이너 내부 포트는 기본값을 유지합니다.

| 서비스 | Host 포트 | Container 포트 | 프로토콜 | 용도 |
|---|---|---|---|---|
| mcp-server | **18000** | 8000 | HTTP | MCP Streamable HTTP, /metrics, /healthz, /readyz |
| postgres | **15432** | 5432 | TCP | PostgreSQL 감사 DB |
| redis | **16379** | 6379 | TCP | 캐시 |
| prometheus | **19090** | 9090 | HTTP | Prometheus UI 및 API |
| grafana | **13000** | 3000 | HTTP | Grafana 대시보드 |

### 엔드포인트 목록

| URL | 설명 |
|---|---|
| `http://localhost:18000/mcp/` | MCP Streamable HTTP endpoint |
| `http://localhost:18000/metrics` | Prometheus scrape endpoint |
| `http://localhost:18000/healthz` | 프로세스 생존 확인 |
| `http://localhost:18000/readyz` | 의존성 준비 상태 확인 |
| `http://localhost:19090` | Prometheus UI |
| `http://localhost:13000` | Grafana UI |

### 기본 계정 정보 (로컬 개발용)

> ⚠️ 아래 값은 로컬 개발 전용입니다. 운영 환경에서는 반드시 변경하세요.

| 서비스 | 계정 | 비밀번호 | 비고 |
|---|---|---|---|
| PostgreSQL | `mcp_user` | `mcp_pass_2024` | 애플리케이션 계정 |
| PostgreSQL | `grafana_readonly` | `readonly_pass_2024` | Grafana 전용 읽기 계정 |
| Grafana | `admin` | `Grafana@2024!` | 관리자 계정 |

---

## 3. 로컬 개발 환경 시작 (5분 퀵스타트)

### Step 1: 환경 변수 파일 준비

```bash
cd mcp-server-howto
cp .env.example .env
# .env 파일은 Git에 커밋하지 않는다 (.gitignore에 포함됨)
```

로컬 개발 시 `.env`를 그대로 사용해도 됩니다.  
(`MCP_AUTH_REQUIRED=false` 기본값으로 인증 없이 동작)

### Step 2: Docker Compose로 전체 스택 기동

```bash
docker compose up --build -d
```

서비스 기동 순서:
1. `postgres` (PostgreSQL 시작 + SQL 초기화 자동 실행)
2. `redis` (캐시 서버)
3. `mcp-server` (postgres, redis healthy 확인 후 기동)
4. `prometheus` (mcp-server healthy 확인 후 기동)
5. `grafana` (prometheus, postgres 기동 후 시작)

### Step 3: 기동 확인

```bash
# 전체 컨테이너 상태 확인
docker compose ps

# MCP 서버 헬스 체크
curl http://localhost:18000/healthz
# 응답: {"status":"healthy"}

# 의존성 준비 상태
curl http://localhost:18000/readyz
# 응답: {"status":"healthy","timestamp":"...","checks":[...]}

# Prometheus 지표 확인
curl http://localhost:18000/metrics | head -30

# 로그 확인
docker compose logs -f mcp-server
```

### Step 4: 종료

```bash
docker compose down          # 컨테이너 삭제, 볼륨 유지
docker compose down -v       # 컨테이너 + 볼륨 모두 삭제 (DB 초기화)
```

---

## 4. 환경 변수 설정

### 핵심 변수 설명

| 변수 | 기본값 | 설명 |
|---|---|---|
| `MCP_ENVIRONMENT` | `local` | 환경 구분 (local/staging/prod) |
| `MCP_HOST` | `0.0.0.0` | 바인딩 IP |
| `MCP_PORT` | `8000` | 바인딩 포트 |
| `MCP_AUTH_REQUIRED` | `false` | JWT 인증 필수 여부 |
| `MCP_AUDIT_ENABLED` | `true` | 감사 로그 활성화 |
| `MCP_AUDIT_DB_DSN` | (예시값) | PostgreSQL 연결 문자열 |
| `MCP_AUDIT_HMAC_SECRET` | (예시값) | 감사 hash chain HMAC secret |
| `MCP_REDIS_URL` | (예시값) | Redis 연결 URL |

### HMAC Secret 생성 방법

```bash
# 64자리 랜덤 hex 생성
python -c "import secrets; print(secrets.token_hex(32))"
# 예: a3f8d1c2e4b6...  (64자리)
```

생성한 값을 `MCP_AUDIT_HMAC_SECRET`에 설정합니다.

### DSN 연결 문자열 형식

```
postgresql://<user>:<password>@<host>:<port>/<database>
redis://[:<password>@]<host>:<port>/<db>
```

---

## 5. MCP 도구 테스트 방법

### 방법 A: MCP Inspector (권장)

```bash
# MCP Inspector 설치 (Node.js 필요)
npx @modelcontextprotocol/inspector http://localhost:18000/mcp/
```

브라우저가 자동으로 열립니다. Tools 탭에서 다음 도구를 테스트합니다:

| Tool | 예시 입력 |
|---|---|
| `lookup_customer` | `customer_id: "CUST-A001"` |
| `search_customers` | `tier: "gold"`, `region: "서울"` |
| `get_customer_orders` | `customer_id: "CUST-D004"` |
| `lookup_document` | `document_id: "DOC-0001"` |
| `search_documents` | `category: "architecture"`, `tag: "MCP"` |
| `update_document` | `document_id: "DOC-0002"`, `status: "published"` |

Resources 탭에서 확인:
- `customers://list` → 예시 고객 ID 5건 목록
- `documents://list` → 예시 문서 ID 4건 목록

### 방법 B: curl로 직접 호출

```bash
# MCP initialize
curl -X POST http://localhost:18000/mcp/ \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
      "protocolVersion": "2024-11-05",
      "capabilities": {},
      "clientInfo": {"name": "test-client", "version": "1.0"}
    }
  }'

# tools/list
curl -X POST http://localhost:18000/mcp/ \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'

# tools/call — lookup_customer
curl -X POST http://localhost:18000/mcp/ \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {
      "name": "lookup_customer",
      "arguments": {"customer_id": "CUST-A001"}
    }
  }'
```

### 방법 C: Python 테스트 스크립트

```bash
# 의존성 설치
pip install mcp httpx pytest pytest-asyncio

# 단위 테스트 실행
cd mcp-server-howto
python -m pytest tests/ -v

# 특정 테스트만
python -m pytest tests/test_tools.py::TestCustomerData -v
python -m pytest tests/test_metrics.py -v
```

### 예시 데이터 목록

#### 고객 (customer_id)

| ID | 이름 | Tier | 지역 | 상태 |
|---|---|---|---|---|
| `CUST-A001` | 김철수 | gold | 서울 | active |
| `CUST-B002` | 이영희 | silver | 부산 | active |
| `CUST-C003` | 박민준 | bronze | 대구 | dormant |
| `CUST-D004` | 최지은 | platinum | 서울 | active |
| `CUST-E005` | 정도현 | silver | 인천 | active |

주문 데이터: `CUST-A001` (3건), `CUST-D004` (2건), 나머지는 0건

#### 문서 (document_id)

| ID | 제목 | 카테고리 | 상태 |
|---|---|---|---|
| `DOC-0001` | MCP 서버 아키텍처 설계서 | architecture | published |
| `DOC-0002` | API 게이트웨이 연동 가이드 | guide | draft |
| `DOC-0003` | Prometheus 지표 명세 | specification | published |
| `DOC-0004` | 보안 감사 정책 | policy | published |

---

## 6. 배포 절차

### 6.1 로컬 → 스테이징 배포

```bash
# 1. 환경 변수 파일 준비
cp .env.example .env.staging
# .env.staging 에서 아래 값 반드시 변경:
#   MCP_ENVIRONMENT=staging
#   MCP_AUTH_REQUIRED=true
#   MCP_AUDIT_HMAC_SECRET=<새로 생성한 64자리 hex>
#   POSTGRES_PASSWORD=<강력한 비밀번호>
#   GF_SECURITY_ADMIN_PASSWORD=<강력한 비밀번호>

# 2. 이미지 빌드
docker compose --env-file .env.staging build

# 3. 기동
docker compose --env-file .env.staging up -d

# 4. 검증
curl http://<staging-host>:18000/healthz
curl http://<staging-host>:18000/readyz
```

### 6.2 Docker Image 태깅 및 레지스트리 푸시

```bash
# 이미지 빌드
docker build -t mcp-server-howto:1.0.0 .

# 레지스트리 푸시 (예: AWS ECR)
aws ecr get-login-password --region ap-northeast-2 | \
  docker login --username AWS --password-stdin <account>.dkr.ecr.ap-northeast-2.amazonaws.com

docker tag mcp-server-howto:1.0.0 \
  <account>.dkr.ecr.ap-northeast-2.amazonaws.com/mcp-server-howto:1.0.0

docker push <account>.dkr.ecr.ap-northeast-2.amazonaws.com/mcp-server-howto:1.0.0
```

### 6.3 Kubernetes 배포 (참고)

운영 환경에서는 다음을 사용한다:

- `Secret`으로 DB 비밀번호, HMAC secret 관리
- `ConfigMap`으로 일반 환경 변수 관리
- readiness probe: `GET /readyz`
- liveness probe: `GET /healthz`
- HPA: CPU/Memory 기반 수평 확장

---

## 7. 모니터링 설정

### 7.1 Grafana 초기 접속

1. `http://localhost:13000` 접속
2. admin / `Grafana@2024!` 로그인
3. 좌측 메뉴 → **Dashboards** → **MCP Server** 폴더
4. **MCP Server Dashboard** 클릭

대시보드는 고정 datasource UID를 사용합니다.

| datasource | UID | 비고 |
|---|---|---|
| Prometheus | `prometheus` | Prometheus 패널 |
| AuditDB | `auditdb` | PostgreSQL 감사 이벤트 패널 |

Grafana 13의 PostgreSQL 패널은 datasource 기본 DB를 `jsonData.database`에서도 참조합니다. `config/grafana/provisioning/datasources/auditdb.yml`의 `database`와 `jsonData.database`가 모두 `mcp_audit`인지 확인합니다.

### 7.2 Prometheus 확인

`http://localhost:19090/targets` 에서 `mcp-server` job이 `UP` 상태인지 확인합니다.

주요 PromQL 쿼리:

```promql
# 최근 5분 Tool 호출량
sum(rate(mcp_tool_calls_total[5m])) by (tool)

# Tool별 오류율
sum(rate(mcp_tool_calls_total{outcome="error"}[5m])) by (tool)
/
clamp_min(sum(rate(mcp_tool_calls_total[5m])) by (tool), 0.001)

# P95 latency
histogram_quantile(0.95, sum(rate(mcp_tool_latency_seconds_bucket[5m])) by (le, tool))

# 거부된 요청 추이
sum(rate(mcp_audit_events_total{outcome="denied"}[5m])) by (action)
```

### 7.3 감사 DB 직접 조회

```bash
# 컨테이너 내부 접속
docker exec -it postgres psql -U mcp_user -d mcp_audit

# 최근 감사 이벤트 20건
SELECT occurred_at, actor_type, action, resource_type, outcome, reason
FROM audit_events
ORDER BY occurred_at DESC
LIMIT 20;

# 거부된 이벤트
SELECT occurred_at, action, outcome, reason
FROM audit_events
WHERE outcome = 'denied'
ORDER BY occurred_at DESC;

# 특정 리소스의 이벤트
SELECT * FROM audit_events
WHERE resource_id_hash = 'sha256:...'
ORDER BY occurred_at DESC;
```

---

## 8. 운영 Runbook

### Case 1: Tool 오류율 급증

**증상**: Grafana 알림 `MCPHighToolErrorRate` 발생

```bash
# 1. 오류 발생 tool 확인
# Prometheus: sum(rate(mcp_tool_calls_total{outcome="error"}[5m])) by (tool)

# 2. 서버 로그 확인
docker compose logs --tail=200 mcp-server | grep ERROR

# 3. 감사 DB에서 실패 이벤트 확인
docker exec -it postgres psql -U mcp_user -d mcp_audit -c \
  "SELECT occurred_at, action, outcome, reason FROM audit_events WHERE outcome='error' ORDER BY occurred_at DESC LIMIT 50;"

# 4. 서비스 재시작 (필요 시)
docker compose restart mcp-server

# 5. 롤백 (이전 이미지로)
docker compose down
docker compose up -d --no-build   # 이전 이미지 사용
```

### Case 2: Permission Denied 급증

**증상**: Grafana 알림 `MCPAuditDeniedSpike` 발생

```bash
# 1. 급증한 action 확인
# Prometheus: sum(rate(mcp_audit_events_total{outcome="denied"}[5m])) by (action)

# 2. 감사 DB에서 패턴 확인
docker exec -it postgres psql -U mcp_user -d mcp_audit -c \
  "SELECT actor_id_hash, action, COUNT(*) as cnt
   FROM audit_events
   WHERE outcome='denied' AND occurred_at > now() - interval '30 minutes'
   GROUP BY actor_id_hash, action
   ORDER BY cnt DESC LIMIT 20;"

# 3. 공격 징후 시: API 게이트웨이에서 해당 IP 차단
# 4. 보안 담당자 알림
```

### Case 3: 감사 DB insert 실패

**증상**: Grafana 알림 `MCPAuditWriteError` 발생

```bash
# 1. PostgreSQL 상태 확인
docker compose ps postgres
docker compose logs postgres --tail=50

# 2. 디스크 사용량 확인
docker exec postgres df -h /var/lib/postgresql/data

# 3. 연결 수 확인
docker exec -it postgres psql -U mcp_user -d mcp_audit -c \
  "SELECT count(*) FROM pg_stat_activity;"

# 4. 서비스 재시작
docker compose restart postgres

# 5. 복구 확인
curl http://localhost:18000/readyz
```

### Case 4: MCP 서버 응답 없음

```bash
# 1. 컨테이너 상태 확인
docker compose ps mcp-server

# 2. 헬스 체크
curl -v http://localhost:18000/healthz

# 3. 로그 확인
docker compose logs mcp-server --tail=100

# 4. 강제 재시작
docker compose restart mcp-server

# 5. 기동 실패 시 이미지 재빌드
docker compose up --build -d mcp-server
```

---

## 9. 배포 체크리스트

### 보안

- [ ] `MCP_AUDIT_HMAC_SECRET` 64자리 랜덤값으로 교체
- [ ] `POSTGRES_PASSWORD` 강력한 비밀번호로 교체
- [ ] `GF_SECURITY_ADMIN_PASSWORD` 변경
- [ ] 운영 환경에서 `MCP_AUTH_REQUIRED=true` 확인
- [ ] `.env` 파일이 Git에 포함되지 않음 확인 (`git status`)
- [ ] 이미지에 secret이 포함되지 않음 확인 (`docker history`)

### 기능

- [ ] `docker compose up --build -d` 정상 기동
- [ ] `curl /healthz` → `{"status":"healthy"}` 확인
- [ ] `curl /readyz` → 모든 checks `healthy` 확인
- [ ] `curl /metrics` → Prometheus 지표 노출 확인
- [ ] MCP Inspector로 tool 6종 모두 정상 응답 확인
- [ ] 감사 DB에 이벤트 insert 확인

### 모니터링

- [ ] Prometheus → `http://localhost:19090/targets` mcp-server `UP` 확인
- [ ] Grafana 대시보드 정상 로드 확인
- [ ] Alert rule 활성화 확인
- [ ] Grafana → AuditDB datasource 연결 확인

### 운영

- [ ] 로그 레벨 설정 확인 (운영 시 INFO 이상)
- [ ] 볼륨 백업 정책 수립 (`postgres-data`)
- [ ] 장애 복구 시나리오 테스트 완료
- [ ] Runbook 공유 완료

---

## 10. 트러블슈팅

### mcp-server 기동 실패

```
Error: ModuleNotFoundError: No module named 'mcp'
```
→ `docker compose up --build` 로 이미지를 재빌드한다.

### PostgreSQL 연결 실패

```
asyncpg.exceptions.InvalidCatalogNameError: database "mcp_audit" does not exist
```
→ `docker compose down -v && docker compose up -d` 로 볼륨을 초기화한다.  
→ SQL 초기화 파일이 `sql/` 폴더에 있는지 확인한다.

### Grafana AuditDB datasource 오류

```
pq: role "grafana_readonly" does not exist
```
→ PostgreSQL 컨테이너가 완전히 기동된 후 SQL이 실행되었는지 확인한다:
```bash
docker exec -it postgres psql -U mcp_user -d mcp_audit -c "\du"
```
→ 역할이 없으면 수동 실행:
```bash
docker exec -it postgres psql -U mcp_user -d mcp_audit -f /docker-entrypoint-initdb.d/001_create_audit_events.sql
```

패널에서 다음 오류가 보이는 경우:

```
You do not currently have a default database configured for this data source.
```

→ `config/grafana/provisioning/datasources/auditdb.yml`에 `database: mcp_audit`와 `jsonData.database: mcp_audit`가 모두 있는지 확인한다.
→ 대시보드의 AuditDB 패널 datasource type이 `grafana-postgresql-datasource`, uid가 `auditdb`인지 확인한다.
→ 설정 수정 후 `docker compose restart grafana`로 provisioning을 다시 읽게 한다.

### Prometheus scrape 실패

`http://localhost:19090/targets` 에서 `mcp-server` job이 `DOWN`인 경우:
1. `docker compose ps mcp-server` 로 서버 상태 확인
2. `curl http://localhost:18000/metrics` 직접 테스트
3. Docker 네트워크 확인: `docker network ls`

### 감사 이벤트가 DB에 저장되지 않음

로컬 환경(`MCP_ENVIRONMENT=local`)에서는 감사 이벤트가 콘솔에만 출력되고  
DB에는 저장되지 않습니다. DB 저장을 테스트하려면:

```bash
MCP_ENVIRONMENT=staging  # 또는 prod
```

으로 환경을 변경하고 서버를 재시작합니다.

## 통합 로그 (Loki + Alloy)

### 일상 운영
- 조회: Grafana → Explore → Loki datasource. 예: `{project="mcp-server-howto", service="mcp-server"} |~ "error"`.
- 대시보드: Grafana → Dashboards → MCP Server → Unified Logs.

### 사전 준비 (최초 1회)
1. `.env`에 `DOCKER_GID`를 호스트 실제 값으로 설정:
   ```
   echo "DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)" >> .env
   ```
2. SELinux 활성 호스트(RHEL/CentOS): `setsebool -P container_use_socket on` (또는 alloy 컨테이너에 `:ro,z`).
3. rootless Docker 환경: `docker-compose.yml`의 docker.sock 경로를 `$XDG_RUNTIME_DIR/docker.sock`로 수정.

### 보존/디스크
- Loki retention: 14일 (`limits_config.retention_period: 336h`). Compactor가 매 10분 주기로 삭제.
- Docker json-file rotation: 50MB × 5 (alloy는 20MB × 3).
- `loki-data` 볼륨 사용량 모니터링: `docker system df -v | grep loki-data`. 80% 초과 시 retention 단축 검토.

### 장애 드릴 (분기마다)
| 드릴 | 명령 | 합격 기준 |
|---|---|---|
| Alloy 재시작 후 positions 보존 | `docker compose restart alloy` | 중복 < 1초 분량 |
| Alloy 재생성 후 positions 보존 | `docker compose rm -sf alloy && docker compose up -d alloy` | 동일 |
| Loki 장기 다운 | `docker compose stop loki && sleep 1800 && docker compose start loki` | 30분 중 < 5분 분량 유실 |
| 짧은 lifespan 컨테이너 수집 | `docker run --rm --network mcp-server-howto_mcp-net alpine echo hi` | Grafana에서 `service="alpine"` 검색 시 line 노출 |
| Retention 동작 | 14일 초과 chunk 디렉터리(`/loki/chunks/`) 삭제 확인 | Compactor 주기 내 사라짐 |

### 롤백
1. `docker compose stop loki alloy && docker compose rm -f loki alloy`
2. `docker volume rm mcp-server-howto_loki-data mcp-server-howto_alloy-data` (선택)
3. `rm -rf config/loki config/alloy config/grafana/provisioning/datasources/loki.yml config/grafana/dashboards/unified-logs.json`
4. `docker-compose.yml`에서 loki/alloy 서비스 + volumes 항목 제거.
5. 각 서비스의 `logging:` 블록은 유지 (rotation은 통합로그와 무관하게 이득).
6. 앱 코드 변경 없음 → 무위험.

### 요청 단위 추적 (request_id, 2A 이후)

응답 헤더 `X-Request-Id` 값을 Grafana 대시보드 **Unified Logs** 의 `request_id` 변수에 입력하면 그 요청의 모든 로그(앱/access/audit-mirror)가 4번째 패널 **Request trace**에 시간순으로 표시된다.

자주 쓰는 LogQL:

| 목적 | 쿼리 |
|---|---|
| 한 요청 전체 동선 | `{project="mcp-server-howto"} \| json \| request_id="<id>"` |
| 에러 라인만 요청 ID와 함께 | `{project="mcp-server-howto"} \| json \| level="ERROR" \| line_format "{{.request_id}} {{.logger}}: {{.msg}}"` |
| 1초 초과 access 라인 | `{project="mcp-server-howto", service="mcp-server"} \| json \| logger="gunicorn.access" \| duration_ms > 1000` |
| 특정 status 코드 (예: 5xx) | `{project="mcp-server-howto", service="mcp-server"} \| json \| logger="gunicorn.access" \| status >= 500` |

주의:
- `__error__=""` 필터를 LogQL 끝에 붙이지 않으면 plain text 잔존 라인이 결과를 오염시킬 수 있다. JSON 본문 쿼리에는 권장.
- `request_id`는 라벨이 아닌 본문 필드 — Loki 인덱스를 폭발시키지 않는다. `label_values()`로 자동완성은 안 됨 (의도).

### 알람 (2C)

Loki 기반 알람 2종이 `config/grafana/provisioning/alerting/`로 provisioning됨. Grafana 재시작 시 자동 등록.

| 룰 | 조건 | 평가 |
|---|---|---|
| `HTTP5xxSpike` | gunicorn.access 5xx rate > 0.5 req/s | 5분 연속 |
| `AppErrorLogSpike` | 앱 ERROR log rate > 5/s | 5분 연속 |

**상태 확인**: Grafana → Alerting → Alert rules → folder `MCP Server`.

**Contact point wiring** (운영 환경에서 1회):
1. Grafana UI → Alerting → Contact points → `default-email`을 실제 채널(Slack webhook/SMTP 등)로 교체.
2. 또는 `config/grafana/provisioning/alerting/contact-points.yaml`을 환경별로 분리해서 마운트.
3. 변경 후 `docker compose restart grafana`.

**임계값 조정**: 실 트래픽 baseline을 1주일 관찰 후 0.5/s, 5/s 값을 환경에 맞게 조정. 룰 파일 직접 수정 후 restart.

**일시 비활성** (점검·배포 중): Grafana UI에서 해당 룰을 "Pause" 토글. provisioning 다음 reload에 다시 활성화됨 — 영구 비활성은 룰 파일에서 제거.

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
