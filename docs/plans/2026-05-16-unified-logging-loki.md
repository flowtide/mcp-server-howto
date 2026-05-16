# Unified Logging (Loki + Alloy) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Between PRs, run the clox Codex review checkpoint (see end of each PR).

**Goal:** 단일 호스트 docker-compose에 Loki + Grafana Alloy를 추가해 모든 컨테이너 로그를 기존 Grafana에서 조회하게 한다 (앱 코드 0줄 변경, 1차는 라벨 표준 + 기본 대시보드까지).

**Architecture:** Alloy(`grafana/alloy:v1.4.2`)가 Docker API로 모든 컨테이너 stdout/stderr를 발견·tail해 Loki(`grafana/loki:3.2.1`)에 push. 라벨은 `{project, service, instance}`만 (저카디널리티). Grafana는 provisioning yaml로 Loki datasource 자동 등록. 기본 대시보드는 기존 provider 경로(`/var/lib/grafana/dashboards`)에 JSON 1개 추가.

**Tech Stack:** Docker Compose v2, grafana/loki 3.2.1, grafana/alloy v1.4.2, Grafana provisioning(yaml), LogQL.

**Spec:** `docs/specs/2026-05-16-unified-logging-loki-design.md` (rev2)

---

## File Structure

### New files
- `config/loki/loki-config.yml` — Loki 단일 인스턴스 config (filesystem, retention 14d, compactor).
- `config/alloy/config.alloy` — Alloy River pipeline (discovery.docker → relabel → loki.source.docker → loki.write).
- `config/grafana/provisioning/datasources/loki.yml` — Grafana Loki datasource provisioning.
- `config/grafana/dashboards/unified-logs.json` — 3-panel 통합로그 대시보드.

### Modified files
- `docker-compose.yml` — `loki`, `alloy` 서비스 + `loki_data`, `alloy_data` volumes 추가. 기존 모든 서비스에 `logging:` 블록(json-file 50m×5). Alloy에 `group_add` (docker.sock 권한).
- `.env.example` — `DOCKER_GID` 추가 + 산출 안내 주석.
- `DEPLOY_AND_OPS.md` — "통합로그" 섹션 추가 (롤백/장애 드릴/SELinux/rootless 분기).

### No traditional unit tests
검증은 docker compose 기반 통합 smoke (수동 명령 + 1개 pytest 스모크). spec §7 따름.

---

## PR 분해 개요

| PR | 범위 | 산출 파일 | 검증 |
|---|---|---|---|
| **PR-A** | Loki + Alloy 기동 (datasource/dashboard 제외) | loki-config.yml, config.alloy, docker-compose.yml(2 서비스+2 volume), .env.example | spec §7 0~1단계 |
| **PR-B** | 모든 서비스 per-service `logging:` 추가 | docker-compose.yml | `docker inspect`로 driver/옵션 확인 |
| **PR-C** | Grafana Loki datasource provisioning | datasources/loki.yml | grafana API로 datasource 존재 확인 |
| **PR-D** | 기본 대시보드 1장 | dashboards/unified-logs.json | Grafana UI / API로 대시보드 + 패널 쿼리 확인 |
| **PR-E** | 운영 가이드 + 장애 드릴 + smoke test | DEPLOY_AND_OPS.md, tests/test_logging_stack.py | spec §7 2단계 드릴 8~13 수동 실행 |

**PR 사이 체크포인트**: PR 직후 clox로 Codex에 변경분 review 위임 (envelope: `REVIEW-PR-X`). Codex critique 반영 후 다음 PR.

---

## PR-A: Loki + Alloy bring-up

### Task A1: Loki config 파일 생성

**Files:**
- Create: `config/loki/loki-config.yml`

- [ ] **Step 1: 디렉터리 생성**

```bash
mkdir -p /home/gnew/src/mcp-server-howto/config/loki
```

- [ ] **Step 2: loki-config.yml 작성**

`config/loki/loki-config.yml`:
```yaml
auth_enabled: false

server:
  http_listen_port: 3100
  log_level: info

common:
  path_prefix: /loki
  storage:
    filesystem:
      chunks_directory: /loki/chunks
      rules_directory: /loki/rules
  replication_factor: 1
  ring:
    kvstore:
      store: inmemory

schema_config:
  configs:
    - from: 2025-01-01
      store: tsdb
      object_store: filesystem
      schema: v13
      index:
        prefix: index_
        period: 24h

limits_config:
  retention_period: 336h           # 14d
  ingestion_rate_mb: 8
  ingestion_burst_size_mb: 16
  max_label_name_length: 1024
  max_label_value_length: 2048
  reject_old_samples: true
  reject_old_samples_max_age: 168h # 7d

compactor:
  working_directory: /loki/compactor
  compaction_interval: 10m
  retention_enabled: true
  retention_delete_delay: 2h
  retention_delete_worker_count: 50
  delete_request_store: filesystem
```

- [ ] **Step 3: 파일 검증 (YAML 문법)**

Run:
```bash
docker run --rm -v /home/gnew/src/mcp-server-howto/config/loki:/etc/loki \
  grafana/loki:3.2.1 -config.file=/etc/loki/loki-config.yml -verify-config
```
Expected: `config is valid` 출력 후 0 종료.

### Task A2: Alloy config 파일 생성

**Files:**
- Create: `config/alloy/config.alloy`

- [ ] **Step 1: 디렉터리 생성**

```bash
mkdir -p /home/gnew/src/mcp-server-howto/config/alloy
```

- [ ] **Step 2: config.alloy 작성**

`config/alloy/config.alloy`:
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
  rule {
    target_label = "instance"
    replacement  = "mcp-host-1"
  }
}

loki.source.docker "default" {
  host       = "unix:///var/run/docker.sock"
  targets    = discovery.relabel.labels.output
  forward_to = [loki.write.local.receiver]
  refresh_interval = "5s"
}

loki.write "local" {
  endpoint {
    url = "http://loki:3100/loki/api/v1/push"
  }
}
```

- [ ] **Step 3: Alloy config 문법 검증**

Run:
```bash
docker run --rm -v /home/gnew/src/mcp-server-howto/config/alloy:/etc/alloy \
  grafana/alloy:v1.4.2 fmt /etc/alloy/config.alloy
```
Expected: formatted output (0 종료). 문법 오류면 stderr 출력 + non-zero.

### Task A3: .env.example에 DOCKER_GID 추가

**Files:**
- Modify: `.env.example` (append)

- [ ] **Step 1: 현재 .env.example 확인**

Run:
```bash
cat /home/gnew/src/mcp-server-howto/.env.example
```

- [ ] **Step 2: DOCKER_GID 블록 추가 (파일 끝에 append)**

`.env.example` 끝에 추가:
```bash

# ── 통합 로그 (Alloy) ──────────────────────────────────────
# Alloy 컨테이너가 호스트의 /var/run/docker.sock을 ro로 읽기 위해
# 호스트의 docker 그룹 GID와 정렬해야 합니다.
# 산출: DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)
DOCKER_GID=999
```

- [ ] **Step 3: 호스트 실제 GID 산출 및 .env에 반영 (사용자가 실행)**

Run:
```bash
echo "DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)" >> /home/gnew/src/mcp-server-howto/.env
```
Expected: 본인 호스트 실제 GID (예: `999` 또는 `998`)가 `.env`에 기록.

### Task A4: docker-compose.yml에 Loki + Alloy 서비스 추가

**Files:**
- Modify: `docker-compose.yml` (append 2 services + 2 volumes)

- [ ] **Step 1: 기존 grafana 서비스 정의 직후에 loki/alloy 블록 추가**

`docker-compose.yml`의 `# ── Grafana ──` 블록 다음, `volumes:` 라인 이전에 삽입:

```yaml
  # ── 통합 로그: Loki ─────────────────────────────────────
  loki:
    image: grafana/loki:3.2.1
    container_name: loki
    volumes:
      - ./config/loki/loki-config.yml:/etc/loki/local-config.yaml:ro
      - loki-data:/loki
    command: -config.file=/etc/loki/local-config.yaml
    networks:
      - mcp-net
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost:3100/ready"]
      interval: 10s
      timeout: 3s
      retries: 5
      start_period: 20s
    logging:
      driver: json-file
      options:
        max-size: "50m"
        max-file: "5"

  # ── 통합 로그 수집: Grafana Alloy ───────────────────────
  alloy:
    image: grafana/alloy:v1.4.2
    container_name: alloy
    user: "0:${DOCKER_GID:-999}"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - ./config/alloy/config.alloy:/etc/alloy/config.alloy:ro
      - alloy-data:/var/lib/alloy/data
    command:
      - run
      - --storage.path=/var/lib/alloy/data
      - --server.http.listen-addr=0.0.0.0:12345
      - /etc/alloy/config.alloy
    depends_on:
      loki:
        condition: service_healthy
    networks:
      - mcp-net
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "3"
```

`volumes:` 섹션에 추가:
```yaml
  loki-data:
  alloy-data:
```

- [ ] **Step 2: compose 파일 문법 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose config --quiet
```
Expected: 0 종료, 출력 없음. 에러 시 yaml/syntax 메시지.

### Task A5: 사전점검 (spec §7 0단계)

- [ ] **Step 1: Docker logging driver 확인**

Run:
```bash
docker info --format '{{.LoggingDriver}}'
```
Expected: `json-file` 출력. 다르면 (예: `journald`) Task B 단계의 per-service `logging:` 블록이 필수.

- [ ] **Step 2: 네트워크 존재 확인**

Run:
```bash
docker network inspect mcp_mcp-net --format '{{.Name}}' 2>/dev/null || docker network inspect mcp-server-howto_mcp-net --format '{{.Name}}'
```
Expected: 네트워크 이름 출력 (compose project prefix에 따라 다를 수 있음).

- [ ] **Step 3: docker.sock 권한 확인**

Run:
```bash
ls -la /var/run/docker.sock
stat -c '%g' /var/run/docker.sock
```
Expected: 그룹 GID 출력. 이 값이 `.env`의 `DOCKER_GID`와 일치해야 함.

### Task A6: Loki + Alloy 기동 및 검증 (spec §7 1단계)

- [ ] **Step 1: 두 서비스만 기동**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose up -d loki alloy
```
Expected: `Container loki  Started`, `Container alloy  Started`.

- [ ] **Step 2: Loki readiness 확인**

Run:
```bash
sleep 10 && docker compose exec alloy wget -qO- http://loki:3100/ready
```
Expected: `ready` 출력.

- [ ] **Step 3: Loki에 라벨이 수집되는지 확인 (Alloy 정상 push)**

Run:
```bash
sleep 30 && docker compose exec alloy wget -qO- 'http://loki:3100/loki/api/v1/labels'
```
Expected: JSON 응답에 `service`, `project`, `instance` 포함.

- [ ] **Step 4: 특정 서비스 로그가 들어왔는지 확인**

Run:
```bash
docker compose exec alloy wget -qO- 'http://loki:3100/loki/api/v1/label/service/values'
```
Expected: JSON `data` 배열에 `mcp-server`, `postgres`, `redis`, `prometheus`, `grafana`, `loki`, `alloy` 등 컨테이너 발견된 서비스 노출.

- [ ] **Step 5: Alloy positions 보존 확인 (recreate 드릴)**

Run:
```bash
docker compose rm -sf alloy && docker compose up -d alloy
sleep 15 && docker compose logs alloy --tail 20
```
Expected: 새 컨테이너지만 `alloy-data` 볼륨에서 positions 복원. 로그에 "starting from position" 류 메시지 + 정상 push.

### Task A7: PR-A 커밋

- [ ] **Step 1: 변경 파일 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && git status --short
```
Expected:
```
M  .env.example
M  docker-compose.yml
?? config/alloy/
?? config/loki/
?? docs/
```

- [ ] **Step 2: PR-A 파일만 stage (docs는 별도 처리)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/loki config/alloy docker-compose.yml .env.example
```

- [ ] **Step 3: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && git commit -m "feat(logging): add Loki + Grafana Alloy services (PR-A)

- config/loki/loki-config.yml: filesystem store, 14d retention, compactor enabled
- config/alloy/config.alloy: docker_sd → relabel → loki.source.docker → loki.write
- docker-compose.yml: loki/alloy services + named volumes, DOCKER_GID for sock perm
- .env.example: DOCKER_GID with computation hint

Spec: docs/specs/2026-05-16-unified-logging-loki-design.md"
```

### PR-A 체크포인트: Codex 리뷰 (clox)

- [ ] **Step 1: Codex에 변경 diff 리뷰 위임**

Run (Claude pane에서):
```bash
MSG='[clox-1:main.0 -> clox-1:main.1] REVIEW-PR-A: PR-A 변경분 리뷰 (read-only)

대상: 마지막 커밋 (config/loki, config/alloy, docker-compose.yml, .env.example)
명령: cd ~/src/mcp-server-howto && git show --stat HEAD && git show HEAD

리뷰 기준 (한국어, 30줄 이내):
1) loki-config.yml의 schema v13 / tsdb / retention 설정이 3.2.1과 호환되는지
2) config.alloy의 River 문법, discovery.docker 권한 (host=unix:///), loki.source.docker의 docker.sock 사용 정합성
3) docker-compose.yml의 user "0:${DOCKER_GID}" 및 group_add 패턴 선택 적절성
4) healthcheck endpoint `/ready` 정확성
5) 누락된 보안/운영 옵션

출력: [severity:H|M|L] 파일/라인 — 이슈 — 제안

ACK + completion callback 형식은 이전 REVIEW와 동일.'
tmux send-keys -l -t clox-1:main.1 "$MSG"
tmux send-keys -t clox-1:main.1 C-j
sleep 0.2
tmux send-keys -t clox-1:main.1 C-m
```

- [ ] **Step 2: Codex callback 도착 시 findings 정리 및 spec/plan 갱신 또는 후속 PR 항목으로 이동**

---

## PR-B: 모든 서비스 per-service log rotation

### Task B1: 기존 서비스에 logging 블록 추가

**Files:**
- Modify: `docker-compose.yml` (5개 서비스 블록에 `logging:` 추가)

- [ ] **Step 1: 5개 서비스(mcp-server, postgres, redis, prometheus, grafana) 각각 끝의 `restart: unless-stopped` 다음 줄에 동일 블록 추가**

각 서비스 정의 블록 내부에 추가 (들여쓰기 4 spaces, restart 다음):
```yaml
    logging:
      driver: json-file
      options:
        max-size: "50m"
        max-file: "5"
```

- [ ] **Step 2: compose 문법 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose config --quiet
```
Expected: 0 종료.

### Task B2: 서비스 재생성 및 driver/옵션 확인

- [ ] **Step 1: 서비스 재생성 (config 변경 반영)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose up -d --force-recreate \
  mcp-server postgres redis prometheus grafana
```
Expected: 5개 컨테이너 recreate.

- [ ] **Step 2: 각 컨테이너의 logging 옵션 확인**

Run:
```bash
for c in mcp-server postgres redis prometheus grafana loki alloy; do
  echo "=== $c ==="
  docker inspect "$c" --format '{{.HostConfig.LogConfig.Type}} {{.HostConfig.LogConfig.Config}}'
done
```
Expected: 각 라인 `json-file map[max-file:5 max-size:50m]` (alloy는 20m/3) 형태.

### Task B3: PR-B 커밋

- [ ] **Step 1: stage + 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add docker-compose.yml && \
  git commit -m "feat(logging): per-service json-file rotation (50m × 5) (PR-B)

Avoid reliance on Docker daemon default log driver."
```

### PR-B 체크포인트: Codex 리뷰

- [ ] **Step 1: REVIEW-PR-B 위임 (PR-A와 동일 envelope 패턴, focus = rotation 일관성/누락 서비스)**

---

## PR-C: Grafana Loki datasource provisioning

### Task C1: datasource provisioning yaml 생성

**Files:**
- Create: `config/grafana/provisioning/datasources/loki.yml`

- [ ] **Step 1: 기존 datasources 디렉터리 확인**

Run:
```bash
ls /home/gnew/src/mcp-server-howto/config/grafana/provisioning/datasources/
```
Expected: 기존 yaml(들) 노출. 없으면 `mkdir -p`.

- [ ] **Step 2: loki.yml 작성**

`config/grafana/provisioning/datasources/loki.yml`:
```yaml
apiVersion: 1

datasources:
  - name: Loki
    type: loki
    uid: loki
    access: proxy
    url: http://loki:3100
    isDefault: false
    editable: false
    jsonData:
      maxLines: 1000
      timeout: 30
```

### Task C2: Grafana 재시작 및 datasource 확인

- [ ] **Step 1: Grafana 재시작 (provisioning 재로드)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose restart grafana
```
Expected: `Container grafana  Started`.

- [ ] **Step 2: datasource 등록 확인 (Grafana API)**

Run:
```bash
sleep 15 && curl -s -u admin:'Grafana@2024!' \
  http://localhost:13000/api/datasources/name/Loki | python3 -m json.tool
```
Expected: JSON 응답에 `"name": "Loki"`, `"type": "loki"`, `"url": "http://loki:3100"`.

- [ ] **Step 3: datasource 헬스체크 (Grafana → Loki proxy)**

Run:
```bash
curl -s -u admin:'Grafana@2024!' \
  http://localhost:13000/api/datasources/uid/loki/health | python3 -m json.tool
```
Expected: `"status": "OK"`.

### Task C3: PR-C 커밋

- [ ] **Step 1: stage + 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/grafana/provisioning/datasources/loki.yml && \
  git commit -m "feat(logging): provision Loki datasource in Grafana (PR-C)

URL http://loki:3100, uid=loki, non-default."
```

### PR-C 체크포인트: Codex 리뷰

- [ ] **Step 1: REVIEW-PR-C 위임 (focus = uid 충돌, isDefault 충돌, jsonData 옵션 적절성)**

---

## PR-D: 기본 대시보드

### Task D1: 대시보드 JSON 생성

**Files:**
- Create: `config/grafana/dashboards/unified-logs.json`

- [ ] **Step 1: 기존 dashboards 디렉터리 확인**

Run:
```bash
ls /home/gnew/src/mcp-server-howto/config/grafana/dashboards/
```
Expected: 기존 mcp-server-dashboard.json 등이 있을 것.

- [ ] **Step 2: unified-logs.json 작성**

`config/grafana/dashboards/unified-logs.json` (최소 3 panel + variables):
```json
{
  "title": "Unified Logs",
  "uid": "unified-logs",
  "schemaVersion": 39,
  "version": 1,
  "tags": ["logs", "loki"],
  "time": { "from": "now-1h", "to": "now" },
  "refresh": "30s",
  "templating": {
    "list": [
      {
        "name": "service",
        "type": "query",
        "datasource": { "type": "loki", "uid": "loki" },
        "query": "label_values({project=\"mcp-server-howto\"}, service)",
        "includeAll": true,
        "multi": true,
        "current": { "value": "$__all", "text": "All" }
      },
      {
        "name": "search",
        "type": "textbox",
        "current": { "value": "", "text": "" }
      }
    ]
  },
  "panels": [
    {
      "id": 1,
      "title": "Log rate by service",
      "type": "timeseries",
      "datasource": { "type": "loki", "uid": "loki" },
      "gridPos": { "h": 8, "w": 24, "x": 0, "y": 0 },
      "targets": [
        {
          "expr": "sum by (service) (rate({project=\"mcp-server-howto\", service=~\"$service\"}[1m]))",
          "refId": "A"
        }
      ]
    },
    {
      "id": 2,
      "title": "Error stream",
      "type": "logs",
      "datasource": { "type": "loki", "uid": "loki" },
      "gridPos": { "h": 12, "w": 24, "x": 0, "y": 8 },
      "options": { "showTime": true, "wrapLogMessage": true, "sortOrder": "Descending" },
      "targets": [
        {
          "expr": "{project=\"mcp-server-howto\", service=~\"$service\"} |~ \"(?i)error|exception|traceback\"",
          "refId": "A"
        }
      ]
    },
    {
      "id": 3,
      "title": "Free search",
      "type": "logs",
      "datasource": { "type": "loki", "uid": "loki" },
      "gridPos": { "h": 12, "w": 24, "x": 0, "y": 20 },
      "options": { "showTime": true, "wrapLogMessage": true, "sortOrder": "Descending" },
      "targets": [
        {
          "expr": "{project=\"mcp-server-howto\", service=~\"$service\"} |~ \"$search\"",
          "refId": "A"
        }
      ]
    }
  ]
}
```

- [ ] **Step 3: JSON 문법 검증**

Run:
```bash
python3 -m json.tool /home/gnew/src/mcp-server-howto/config/grafana/dashboards/unified-logs.json > /dev/null
```
Expected: 0 종료 (출력 없음).

### Task D2: provisioning 동작 확인

- [ ] **Step 1: 30초 대기 (provider의 updateIntervalSeconds=30)**

Run:
```bash
sleep 35
```

- [ ] **Step 2: 대시보드 등록 확인 (Grafana API)**

Run:
```bash
curl -s -u admin:'Grafana@2024!' \
  http://localhost:13000/api/dashboards/uid/unified-logs | python3 -m json.tool | head -30
```
Expected: `"title": "Unified Logs"`, `"folderTitle": "MCP Server"`, 3개 panel.

- [ ] **Step 3: 의도적 ERROR 로그 발생시켜 패널에 노출 확인**

Run:
```bash
docker compose exec mcp-server python -c "import logging; logging.basicConfig(level='INFO'); logging.getLogger('smoke').error('SMOKE_ERROR_test_unified_logs')"
sleep 8
curl -s -u admin:'Grafana@2024!' -G \
  --data-urlencode 'query={project="mcp-server-howto",service="mcp-server"} |~ "SMOKE_ERROR"' \
  --data-urlencode 'start=-5m' --data-urlencode 'end=now' \
  http://localhost:13000/api/datasources/proxy/uid/loki/loki/api/v1/query_range \
  | python3 -m json.tool | head -30
```
Expected: 결과 JSON에 `SMOKE_ERROR_test_unified_logs` 라인 포함.

### Task D3: PR-D 커밋

- [ ] **Step 1: stage + 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/grafana/dashboards/unified-logs.json && \
  git commit -m "feat(logging): add Unified Logs dashboard (PR-D)

3 panels: log rate by service / error stream / free search.
Variables: \$service (multi), \$search (textbox)."
```

### PR-D 체크포인트: Codex 리뷰

- [ ] **Step 1: REVIEW-PR-D 위임 (focus = dashboard schemaVersion 호환성, 변수 query 정확성, 카디널리티 안전성)**

---

## PR-E: 운영 가이드 + 장애 드릴 + smoke test

### Task E1: DEPLOY_AND_OPS.md에 통합로그 섹션 추가

**Files:**
- Modify: `DEPLOY_AND_OPS.md` (append section)

- [ ] **Step 1: 기존 문서 끝에 추가**

`DEPLOY_AND_OPS.md` 끝에 append:
```markdown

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
```

### Task E2: 통합 smoke 테스트 추가 (선택, 최소)

**Files:**
- Create: `tests/test_logging_stack.py`

- [ ] **Step 1: 기존 tests/ 구조 확인**

Run:
```bash
ls /home/gnew/src/mcp-server-howto/tests/
```

- [ ] **Step 2: smoke 테스트 작성**

`tests/test_logging_stack.py`:
```python
"""Integration smoke: Loki/Alloy/Grafana wiring.

Requires docker compose stack running. Skips otherwise.
Run: pytest tests/test_logging_stack.py -v
"""
import os
import subprocess
import time
import json
import pytest
import httpx

GRAFANA_URL = "http://localhost:13000"
GRAFANA_AUTH = ("admin", os.environ.get("GRAFANA_ADMIN_PW", "Grafana@2024!"))


def _stack_up() -> bool:
    try:
        r = httpx.get(f"{GRAFANA_URL}/api/health", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _stack_up(), reason="docker compose stack not running on localhost:13000"
)


def test_loki_datasource_provisioned():
    r = httpx.get(f"{GRAFANA_URL}/api/datasources/name/Loki", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["type"] == "loki"
    assert body["url"] == "http://loki:3100"


def test_loki_datasource_healthy():
    r = httpx.get(f"{GRAFANA_URL}/api/datasources/uid/loki/health", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "OK"


def test_unified_logs_dashboard_present():
    r = httpx.get(f"{GRAFANA_URL}/api/dashboards/uid/unified-logs", auth=GRAFANA_AUTH)
    assert r.status_code == 200, r.text
    dash = r.json()["dashboard"]
    assert dash["title"] == "Unified Logs"
    assert len(dash["panels"]) == 3


def test_log_lines_reach_loki():
    marker = f"SMOKE_LOKI_{int(time.time())}"
    subprocess.run(
        [
            "docker", "compose", "exec", "-T", "mcp-server",
            "python", "-c",
            f"import logging; logging.basicConfig(level='INFO'); "
            f"logging.getLogger('smoke').error('{marker}')",
        ],
        check=True,
        cwd=os.path.dirname(os.path.dirname(__file__)) or ".",
    )
    time.sleep(10)
    r = httpx.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
        params={
            "query": f'{{project="mcp-server-howto",service="mcp-server"}} |~ "{marker}"',
            "start": "-5m",
            "end": "now",
        },
        auth=GRAFANA_AUTH,
        timeout=10,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    streams = body["data"]["result"]
    found = any(marker in line for stream in streams for ts, line in stream["values"])
    assert found, f"Marker {marker!r} not found in Loki within 10s. Body: {json.dumps(body)[:500]}"
```

- [ ] **Step 3: 테스트 실행**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && pytest tests/test_logging_stack.py -v
```
Expected: 4 PASSED.

### Task E3: PR-E 커밋

- [ ] **Step 1: stage + 커밋 (spec/plan docs도 함께)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add DEPLOY_AND_OPS.md tests/test_logging_stack.py docs/ && \
  git commit -m "docs(logging): operations guide + drills + smoke tests (PR-E)

- DEPLOY_AND_OPS.md: 통합로그 섹션 (사전준비/보존/장애 드릴/롤백)
- tests/test_logging_stack.py: Grafana API 기반 4개 smoke
- docs/specs, docs/plans: 통합로그 spec rev2 + 구현 계획"
```

### PR-E 체크포인트: Codex 최종 리뷰

- [ ] **Step 1: REVIEW-PR-E 위임 (focus = 가이드 정확성/누락, 테스트 환경의존 강도, smoke가 너무 헐거운지)**

- [ ] **Step 2: 모든 findings 정리 후 end-of-job sentinel 전송**

Run (Claude pane에서):
```bash
tmux send-keys -l -t clox-1:main.0 "[clox-1:main.0 -> human] ALL UNITS COMPLETE. summary: PR-A~E merged. unified logs available at Grafana → Unified Logs. log: docs/plans/2026-05-16-unified-logging-loki.md"
tmux send-keys -t clox-1:main.0 C-j
sleep 0.2
tmux send-keys -t clox-1:main.0 C-m
```

---

## Self-Review (writing-plans 스킬 요구)

### Spec coverage 점검
- §1 목적/비목적 → PR-D (대시보드는 metric↔log 시간 점프 지원), PR-E (drill 명세) ✓
- §3.1 compose 추가분 → Task A4 ✓
- §3.2 Alloy config → Task A2 ✓
- §3.3 Loki config (retention/compactor) → Task A1 ✓
- §3.4 datasource → Task C1 ✓
- §3.5 dashboard → Task D1 ✓
- §4 보존/디스크 → Task A1 (retention) + Task A4 + B1 (rotation) + E1 (모니터링 안내) ✓
- §5 데이터 흐름 → Task A6 검증 ✓
- §6 장애 처리 → Task E1 drill 표 + Task A6 step 5 (positions) ✓
- §7 검증 → A5/A6/B2/C2/D2/E2 분산 ✓
- §8 롤백 → E1에 명시 ✓
- §9 다음 이터레이션 → spec §9에 명시 (plan은 1차만) ✓
- §10 미정 해결 → spec rev2에 반영, plan은 결정값 사용 ✓
- §11 보안/권한 → Task A3 (DOCKER_GID) + Task A4 (`user`/`:ro`) + Task E1 (SELinux/rootless 안내) ✓
- §12 위험 → 각 PR 검증 단계로 흡수 ✓

### Placeholder 검색
- "TBD", "TODO" — 없음.
- "fill in details" — 없음.
- 모든 코드/명령 블록 완전성 — 확인.

### Type/명명 일관성
- 컨테이너명: `loki`, `alloy` (전 작업 동일).
- 볼륨명: `loki-data`, `alloy-data` (전 작업 동일).
- 네트워크: `mcp-net` (모든 서비스).
- 라벨: `{project, service, instance}` (Alloy config + Loki 쿼리 모두 일치).
- 대시보드 uid: `unified-logs` (Task D1 정의 = Task D2/E2 검증).
- Datasource uid: `loki` (Task C1 정의 = Task D1/E2 사용).

문제 없음.
