# 통합로그 1차 도입 설계 — Loki + Grafana Alloy

- 작성일: 2026-05-16 (rev2: REVIEW-1 반영, Promtail → Alloy 전환)
- 범위: 단계적 1차 (스택 도입 + 라벨 표준 + 기본 대시보드). 앱 로깅 재설계는 차후 이터레이션.
- 운영 환경: 단일 호스트 docker-compose, 네트워크 `mcp-net`
- 기존 자산: Grafana(Prometheus 연결, image `latest`), `prometheus-client` `/metrics`, `sql/001_create_audit_events.sql`

## 0. 변경 사유 (rev2)
- **Promtail은 2026-05-16 현재 EOL** 이며 Grafana 신규 설치 문서가 Alloy를 권장. 1차부터 Alloy 채택.
- 기존 Grafana dashboard provider 경로(`/var/lib/grafana/dashboards`)에 맞춰 dashboard JSON 배치를 조정.
- retention/디스크 강제력 부족, docker.sock 보안 가드 누락, 장애 드릴 부족 등 REVIEW-1 지적을 반영.

## 1. 목적과 비목적

### 목적 (driver: 운영 디버깅/관측)
- 다수 컨테이너(`mcp-server`, `postgres`, `redis`, ...)의 로그를 한 곳에서 검색.
- 기존 Grafana에서 metrics(Prometheus) ↔ logs(Loki) cross-link.
- 장애 시 metric spike → 같은 시간대/서비스 로그로 점프 (※ 정확한 request 단위 corr_id 점프는 차후 이터레이션 — 현재 앱은 plain text + no request_id).

### 비목적 (이번 이터레이션 아님)
- 앱의 logging 재설계(JSON, structlog).
- request_id / trace_id correlation 주입.
- 알람 룰.
- `audit_events` DB 통합 — 불변 감사 vs 운영 디버깅은 목적이 달라 **계속 분리**.
- 분산 트레이싱(Tempo).

## 2. 아키텍처

```
[mcp-server / postgres / redis / ...]  (각 컨테이너 stdout/stderr)
         │
         ▼
   Docker daemon (json-file driver, max-size 50m / max-file 5)
         │
         ▼  (Docker API 스트림: loki.source.docker)
       [alloy]  ──push──▶  [loki]  ◀──query──  [Grafana(기존)]
                              │
                              ▼
                       loki_data (named volume, 10GB quota, retention 14d)
```
- 앱 코드 0줄 변경.
- 추가 컴포넌트: `loki`, `alloy` 2개 + named volume 2개(`loki_data`, `alloy_data`) + Grafana provisioning 파일 1~2개.

## 3. 컴포넌트

### 3.1 docker-compose.yml 추가분
```yaml
services:
  loki:
    image: grafana/loki:3.2.1   # pin (latest 사용 금지)
    container_name: mcp-loki
    networks: [mcp-net]
    volumes:
      - ./config/loki/loki-config.yml:/etc/loki/local-config.yaml:ro
      - loki_data:/loki
    command: -config.file=/etc/loki/local-config.yaml
    restart: unless-stopped
    # host port는 기본 미노출. 디버깅 필요 시 `--profile debug`로 3100:3100 추가.
    logging:
      driver: json-file
      options: { max-size: "50m", max-file: "5" }

  alloy:
    image: grafana/alloy:v1.4.2  # pin
    container_name: mcp-alloy
    networks: [mcp-net]
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro   # 보안 가드: §11 참고
      - ./config/alloy/config.alloy:/etc/alloy/config.alloy:ro
      - alloy_data:/var/lib/alloy/data    # positions/wal 보존
    command: run /etc/alloy/config.alloy --storage.path=/var/lib/alloy/data
    restart: unless-stopped
    depends_on: [loki]
    logging:
      driver: json-file
      options: { max-size: "20m", max-file: "3" }

volumes:
  loki_data:
  alloy_data:
```
**추가로**: 기존 `mcp-server`, `postgres`, `redis`, `grafana`, `prometheus` 각 서비스에 동일한 `logging:` 블록을 추가 (per-service log rotation 강제, daemon default 미설정 의존 제거).

### 3.2 Alloy config (`config/alloy/config.alloy`)
```alloy
discovery.docker "containers" {
  host = "unix:///var/run/docker.sock"
}

discovery.relabel "labels" {
  targets = discovery.docker.containers.targets

  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_service"]
    target_label  = "service"
  }
  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_project"]
    target_label  = "project"
  }
  // 호스트명을 instance 라벨로
  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_project"]
    target_label  = "instance"
    replacement   = "mcp-host-1"   // 단일호스트 고정
  }
  // container 라벨은 의도적으로 제외 (replica/recreate 시 카디널리티 폭발 방지)
}

loki.source.docker "default" {
  host       = "unix:///var/run/docker.sock"
  targets    = discovery.relabel.labels.output
  forward_to = [loki.write.local.receiver]
  // positions/오프셋은 --storage.path 디렉터리에 자동 저장
}

loki.write "local" {
  endpoint { url = "http://loki:3100/loki/api/v1/push" }
}
```
- **수집 경로는 Docker API 단일 채널** (loki.source.docker). 파일 tail 방식과 혼용하지 않음.
- 기본 라벨: `{project, service, instance}` (저카디널리티).
- `request_id` 등 고카디널리티는 본문에만 — 차후 이터레이션에서 LogQL `| json` parser로 추출.

### 3.3 Loki config (`config/loki/loki-config.yml` 핵심)
```yaml
auth_enabled: false
server: { http_listen_port: 3100 }

common:
  path_prefix: /loki
  storage:
    filesystem:
      chunks_directory: /loki/chunks
      rules_directory:  /loki/rules
  replication_factor: 1
  ring: { kvstore: { store: inmemory } }

schema_config:
  configs:
    - from: 2025-01-01
      store: tsdb
      object_store: filesystem
      schema: v13
      index: { prefix: index_, period: 24h }

limits_config:
  retention_period: 336h        # 14d, 강제 보장의 1차 키
  ingestion_rate_mb: 8
  ingestion_burst_size_mb: 16
  max_label_name_length: 1024
  max_label_value_length: 2048

compactor:
  working_directory: /loki/compactor
  compaction_interval: 10m
  retention_enabled: true
  retention_delete_delay: 2h
  retention_delete_worker_count: 50
  delete_request_store: filesystem
```

### 3.4 Grafana datasource (`config/grafana/provisioning/datasources/loki.yml`)
```yaml
apiVersion: 1
datasources:
  - name: Loki
    type: loki
    uid: loki
    access: proxy
    url: http://loki:3100
    isDefault: false   # Prometheus가 default 유지
    editable: false
```
**적용 방식**: 변경 후 `docker compose restart grafana` (admin API reload는 인증 추가 비용이 커서 생략).
검증: `curl -u admin:<pw> http://localhost:13000/api/datasources/name/Loki` → 200.

### 3.5 기본 대시보드 — 기존 provider 경로 활용
- 기존 provider: `dashboard-provider.yml`이 `/var/lib/grafana/dashboards` 만 읽음 (REVIEW-1 §3.4).
- 따라서 **호스트 경로 `config/grafana/dashboards/unified-logs.json`** 에 저장 (이미 grafana 컨테이너에 마운트된 디렉터리).
- Panel A: 서비스별 라인 rate `sum by (service) (rate({project="mcp-server-howto"}[1m]))`
- Panel B: 에러 stream `{project="mcp-server-howto"} |~ "(?i)error|exception|traceback"`
- Panel C: 자유 검색 — 변수 `$service`, `$search`

## 4. 보존/리소스/디스크

### 강제 키 (단순 문장 X)
| 항목 | 강제 메커니즘 |
|---|---|
| 로그 보존 14일 | `limits_config.retention_period: 336h` + compactor `retention_enabled: true` |
| Docker json 로그 크기 한도 | 각 서비스 compose `logging.options.max-size/max-file` 명시 |
| `loki_data` 디스크 폭주 방지 | 호스트 모니터링 (`df -h` 알림) + retention 동작 검증 매주 |
| `alloy_data` | positions/wal 보존 — 1GB 미만 예상, 별도 알림 불필요 |

### 리소스 한도
- loki: mem 512M / cpu 0.5
- alloy: mem 256M / cpu 0.3

## 5. 데이터 흐름 (한 요청의 동선)
1. 앱이 stdout/stderr로 로그 라인 출력.
2. Docker daemon이 `json-file` driver로 컨테이너 로그 기록 (per-service rotation 50m × 5).
3. Alloy의 `loki.source.docker`가 Docker API로 실시간 스트림 수신 + relabel.
4. Alloy → Loki HTTP push (`/loki/api/v1/push`) — 배치/재시도/positions 자동.
5. Grafana Explore/Dashboard가 LogQL로 Loki 쿼리.

## 6. 에러/장애 처리
- Alloy 재시작: `alloy_data` 볼륨에 positions 저장 → 마지막 오프셋부터 재개.
- Loki 다운 (단기): Alloy가 backoff 재시도, 메모리 + WAL 버퍼.
- Loki 다운 (장기): 버퍼 한도 초과 시 가장 오래된 로그부터 유실 — **운영 디버깅용이라 허용** (감사 데이터는 audit_events에 별도 보존).
- Grafana 다운: Loki 독립 동작. 복구 후 즉시 조회 가능.
- Docker daemon 다운: 컨테이너 자체 정지 → 별 문제 (앱 자체 다운).
- finished container: Alloy는 발견 직후 tail 시작하므로 짧은 lifespan 컨테이너는 일부 누락 가능 — 별도 드릴로 측정.

## 7. 검증 (수동)
**0단계 — 사전 점검**
1. `docker info --format '{{.LoggingDriver}}'` → `json-file` 확인 (다른 driver면 §3.1 logging 블록이 못 잡음).
2. `docker network inspect mcp-net` → 신규 서비스가 같은 네트워크에 attach될 것 확인.
3. `ls -la /var/run/docker.sock` → 권한/그룹 확인 (alloy 컨테이너가 읽을 수 있어야 — §11).

**1단계 — 기동/연결**
4. `docker compose up -d loki alloy` → 5초 후 `docker compose exec alloy wget -qO- http://loki:3100/ready` = `ready`.
5. `docker compose exec alloy wget -qO- http://loki:3100/loki/api/v1/labels` → `project`, `service`, `instance` 노출.
6. Grafana restart 후 datasource Loki 생성 확인 (API 호출).
7. Grafana Explore → `{project="mcp-server-howto"}` → 모든 서비스 로그 노출.

**2단계 — 운영성/장애 드릴**
8. 의도적 ERROR 로그 발생 → 5초 내 Grafana에 노출.
9. `docker compose restart alloy` → 마지막 오프셋부터 재개, 중복 < 1초 분량.
10. `docker compose rm -sf alloy && docker compose up -d alloy` (recreate) → `alloy_data` 볼륨 덕에 positions 유지 확인.
11. `docker compose stop loki` 후 30분 → 재기동 → 30분 분량 중 backoff 정책에 따른 유실량 측정 (예상 < 5분).
12. retention: `loki_data` 일자별 chunk 디렉터리에서 14일 초과 파일이 compactor 주기 내 삭제됨 확인.
13. 짧은 lifespan 컨테이너(`docker run --rm --network mcp-net alpine echo hi`) 로그가 Grafana에 잡히는지 확인 — 누락률 측정.

## 8. 롤백
1. compose에서 `loki`, `alloy` 서비스 제거.
2. `loki_data`, `alloy_data` volume 제거 (선택).
3. `config/grafana/provisioning/datasources/loki.yml`, `config/grafana/dashboards/unified-logs.json`, `config/alloy/`, `config/loki/` 디렉터리 제거.
4. 각 서비스의 `logging:` 블록은 유지 (rotation은 통합로그와 무관하게 이득).
5. 앱 코드 변경 없음 → 무위험.

## 9. 다음 이터레이션 (별도 spec)
- 앱 로깅 JSON 전환 (`python-json-logger` 또는 `structlog` — 이미 deps에 있음).
- Starlette `BaseHTTPMiddleware`로 `X-Request-ID` 주입/전파.
- `asyncpg`, `redis` 호출 시 contextvar로 request_id 부착.
- Alloy `loki.process` 단계에 `stage.json` + `stage.labels(request_id)` 추가 → cross-service tracing.
- 알람 룰 (에러율, 5xx 급증) — Alloy `loki.write` 측 또는 Grafana Alerting.
- (선택) Tempo 도입 시 동일 Alloy binary에 traces pipeline 추가 (collector 추가 없음).

## 10. 미정 → 해결 (REVIEW-1)
| 항목 | 결과 |
|---|---|
| Grafana 존재/버전 | `latest` 사용 중 — **pinning 권장** (별도 PR로 분리 가능) |
| 네트워크 이름 | `mcp-net` 확정 |
| container_name 정책 | 기존 서비스는 고정 사용 중 — 신규 loki/alloy도 동일 (`mcp-loki`, `mcp-alloy`) |
| per-service log driver | 현재 미설정 → 이번 작업에 같이 추가 (§3.1) |
| Grafana dashboard provider 경로 | `/var/lib/grafana/dashboards` → §3.5에 반영 |

## 11. 보안/권한 (신설)
- **docker.sock 마운트는 read-only** (`:ro`) — 컨테이너 생성/실행 권한 차단.
- Alloy 컨테이너는 호스트 그룹의 `docker` 그룹 GID와 정렬 필요. compose에서 `group_add: ["${DOCKER_GID:-999}"]` 추가, `.env`에 `DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)` 산출 안내.
- SELinux 활성 환경: `:ro,z` 옵션 사용 또는 `setsebool -P container_use_socket on` 사전 안내 (배포 가이드에 명시).
- AppArmor 활성 환경: docker-default 프로필로 충분 (별도 프로필 불필요).
- rootless Docker 환경에서는 `/var/run/docker.sock` 경로가 다름 (`$XDG_RUNTIME_DIR/docker.sock`) — README에 분기 안내.
- Loki/Alloy 모두 **호스트 포트 미노출**. 디버깅 시 `--profile debug`로 3100 일시 노출.

## 12. 위험 (요약)
| 위험 | 완화 |
|---|---|
| Alloy 학습비용/문서 부족 | 단순 docker_sd → loki.write 파이프라인만 사용. 공식 예제 그대로. |
| docker.sock RW 마운트 사고 | `:ro` 강제 + 코드 리뷰 체크리스트 항목화. |
| 디스크 폭주 | 14d retention + per-service json-file rotation + 호스트 `df` 알림. |
| 라벨 카디널리티 폭발 | container 라벨 제외, instance 고정. 추후 변경 시 spec 갱신 필수. |
| Grafana provider 경로 mismatch | §3.5에서 기존 경로 따름. PR 리뷰 체크리스트에 항목화. |
| Promtail 자료를 잘못 적용 | rev2부터 Alloy 전용 — Promtail 키워드 사용 금지. |
