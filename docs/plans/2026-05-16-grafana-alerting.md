# Grafana Alerting Implementation Plan (2C)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Loki에 저장된 JSON 로그(2A) 기반으로 Grafana Alerting에 2개 알람(`HTTP5xxSpike`, `AppErrorLogSpike`)을 provisioning YAML로 추가한다.

**Architecture:** Grafana Alerting의 unified alerting + provisioning. Datasource는 Loki(uid=loki). Reduce(last) + threshold expression으로 LogQL `rate(...)` 결과가 임계값을 5분 연속 초과하면 fire. Contact point는 placeholder(`default-email`)만 정의 — 사용자 환경에서 실제 채널 wiring.

**Tech Stack:** Grafana 11.x unified alerting, LogQL `rate()`, YAML provisioning (`/etc/grafana/provisioning/alerting/`).

**Spec:** `docs/specs/2026-05-16-grafana-alerting-design.md`

---

## File Structure

### New files
- `config/grafana/provisioning/alerting/contact-points.yaml` — `default-email` placeholder
- `config/grafana/provisioning/alerting/policies.yaml` — root notification policy
- `config/grafana/provisioning/alerting/rules.yaml` — 2 alert rules under folder "MCP Server", group "mcp-logs"

### Modified files
- `DEPLOY_AND_OPS.md` — 기존 "## 통합 로그" 섹션 끝에 "### 알람 (2C)" subsection 추가
- `tests/test_logging_stack.py` — 2 신규 테스트 (rules + contact-point provisioning 확인)

---

## PR-2C: Loki 기반 Grafana 알람 도입 (단일 PR)

### Task 1: Provisioning YAML 3개 작성

**Files:**
- Create: `config/grafana/provisioning/alerting/contact-points.yaml`
- Create: `config/grafana/provisioning/alerting/policies.yaml`
- Create: `config/grafana/provisioning/alerting/rules.yaml`

- [ ] **Step 1: 디렉터리 생성**

Run:
```bash
mkdir -p /home/gnew/src/mcp-server-howto/config/grafana/provisioning/alerting
```

- [ ] **Step 2: contact-points.yaml 작성**

`config/grafana/provisioning/alerting/contact-points.yaml`:
```yaml
apiVersion: 1
contactPoints:
  - orgId: 1
    name: default-email
    receivers:
      - uid: default-email-receiver
        type: email
        settings:
          addresses: "ops-placeholder@example.invalid"
        disableResolveMessage: false
```

- [ ] **Step 3: policies.yaml 작성**

`config/grafana/provisioning/alerting/policies.yaml`:
```yaml
apiVersion: 1
policies:
  - orgId: 1
    receiver: default-email
    group_by: ["grafana_folder", "alertname"]
    group_wait: 30s
    group_interval: 5m
    repeat_interval: 4h
```

- [ ] **Step 4: rules.yaml 작성**

`config/grafana/provisioning/alerting/rules.yaml`:
```yaml
apiVersion: 1
groups:
  - orgId: 1
    name: mcp-logs
    folder: MCP Server
    interval: 1m
    rules:
      - uid: mcp-http-5xx-spike
        title: HTTP5xxSpike
        condition: C
        data:
          - refId: A
            datasourceUid: loki
            relativeTimeRange:
              from: 300
              to: 0
            model:
              expr: 'sum(rate({project="mcp-server-howto", service="mcp-server"} | json | __error__="" | logger="gunicorn.access" | status >= 500 [5m]))'
              refId: A
              queryType: range
          - refId: B
            datasourceUid: __expr__
            model:
              type: reduce
              reducer: last
              expression: A
              refId: B
          - refId: C
            datasourceUid: __expr__
            model:
              type: threshold
              conditions:
                - evaluator:
                    type: gt
                    params: [0.5]
                  operator:
                    type: and
                  query:
                    params: [B]
                  reducer:
                    type: last
                    params: []
              expression: B
              refId: C
        noDataState: OK
        execErrState: Error
        for: 5m
        annotations:
          summary: "HTTP 5xx rate above 0.5 req/s for 5 min"
          description: 'Grafana Explore: {project="mcp-server-howto"} | json | logger="gunicorn.access" | status >= 500'
        labels:
          severity: warning
      - uid: mcp-app-error-log-spike
        title: AppErrorLogSpike
        condition: C
        data:
          - refId: A
            datasourceUid: loki
            relativeTimeRange:
              from: 300
              to: 0
            model:
              expr: 'sum(rate({project="mcp-server-howto", service="mcp-server"} | json | __error__="" | level="ERROR" [5m]))'
              refId: A
              queryType: range
          - refId: B
            datasourceUid: __expr__
            model:
              type: reduce
              reducer: last
              expression: A
              refId: B
          - refId: C
            datasourceUid: __expr__
            model:
              type: threshold
              conditions:
                - evaluator:
                    type: gt
                    params: [5]
                  operator:
                    type: and
                  query:
                    params: [B]
                  reducer:
                    type: last
                    params: []
              expression: B
              refId: C
        noDataState: OK
        execErrState: Error
        for: 5m
        annotations:
          summary: "App ERROR log rate above 5/s for 5 min"
          description: 'Grafana Explore: {project="mcp-server-howto"} | json | level="ERROR"'
        labels:
          severity: warning
```

- [ ] **Step 5: YAML 문법 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  for f in config/grafana/provisioning/alerting/*.yaml; do
    echo "=== $f ==="
    python3 -c "import yaml,sys; yaml.safe_load(open(sys.argv[1])); print('ok')" "$f"
  done
```
Expected: 3 × `ok`.

### Task 2: docker-compose에 provisioning mount 확인

**Files:**
- (read-only verification)

- [ ] **Step 1: 기존 grafana 서비스의 provisioning mount 확인**

Run:
```bash
grep -n 'provisioning' /home/gnew/src/mcp-server-howto/docker-compose.yml
```
Expected: `./config/grafana/provisioning:/etc/grafana/provisioning:ro` 라인 존재.

새 `alerting/` 하위 디렉터리는 같은 mount 경로 아래 자동 포함되므로 compose 변경 불필요.

### Task 3: Grafana 재시작 + provisioning 로드 확인

- [ ] **Step 1: Grafana 재시작**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose restart grafana
sleep 20
```

- [ ] **Step 2: Grafana logs에서 provisioning 오류 없음 확인**

Run:
```bash
docker compose logs grafana --since 60s 2>&1 | grep -iE 'error|warn' | grep -iE 'alert|provision' | head -10
```
Expected: 빈 출력 또는 무관한 warning만 (이메일 SMTP 미설정 관련 1줄 정도는 허용).

- [ ] **Step 3: Provisioning API로 룰 확인 (GET)**

Run:
```bash
curl -s -u admin:'Grafana@2024!' http://localhost:13000/api/v1/provisioning/alert-rules | python3 -m json.tool | head -60
```
Expected: 응답 JSON 배열에 `uid: mcp-http-5xx-spike`와 `uid: mcp-app-error-log-spike` 둘 다 포함. 각 룰의 `condition: "C"`, `for: "5m0s"` (Grafana가 정규화 포맷).

- [ ] **Step 4: Contact point 확인**

Run:
```bash
curl -s -u admin:'Grafana@2024!' http://localhost:13000/api/v1/provisioning/contact-points | python3 -m json.tool
```
Expected: `name: default-email` 1건 포함.

### Task 4: smoke 테스트 추가 (TDD: 기존 stack 가동 상태 가정)

**Files:**
- Modify: `tests/test_logging_stack.py` (파일 끝에 2개 함수 append)

- [ ] **Step 1: 테스트 함수 추가**

`tests/test_logging_stack.py` 파일 끝에 append:
```python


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
```

- [ ] **Step 2: 테스트 실행**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_stack.py -v
```
Expected: 7 PASSED (기존 5 + 신규 2).

### Task 5: DEPLOY_AND_OPS.md 섹션 추가

**Files:**
- Modify: `DEPLOY_AND_OPS.md`

- [ ] **Step 1: 기존 "### 요청 단위 추적" 다음 위치 확인**

Run:
```bash
grep -n '### 요청 단위 추적' /home/gnew/src/mcp-server-howto/DEPLOY_AND_OPS.md
```

- [ ] **Step 2: 그 subsection 끝에 다음 markdown append**

`DEPLOY_AND_OPS.md`의 "### 요청 단위 추적 (request_id, 2A 이후)" subsection 본문 끝(다음 `### ` 또는 `## ` 헤더 직전, 혹은 파일 끝)에 append:
```markdown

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
```

### Task 6: 종단 검증 (의도 트리거로 fire 발생 확인)

- [ ] **Step 1: 인위적 ERROR 로그 폭증 → fire 진입 확인 (10분 소요)**

Run:
```bash
# 10초 동안 매 0.05초마다 ERROR 로그 1건 = 약 200/s — 임계 5/s 훌쩍 초과
for i in $(seq 1 200); do
  docker compose exec -T mcp-server sh -c \
    "echo '{\"ts\":\"$(date -u +%Y-%m-%dT%H:%M:%S.000Z)\",\"level\":\"ERROR\",\"logger\":\"smoke.test\",\"msg\":\"intentional_burst_${i}\"}' > /proc/1/fd/2"
  sleep 0.05
done
# Grafana는 60s 주기로 평가 + for: 5m 누적. 약 6분 후 fire 진입.
sleep 360
curl -s -u admin:'Grafana@2024!' \
  http://localhost:13000/api/v1/provisioning/alert-rules/mcp-app-error-log-spike | python3 -m json.tool | head -20
# 별도로 alertmanager 상태 (내장)
curl -s -u admin:'Grafana@2024!' \
  http://localhost:13000/api/alertmanager/grafana/api/v2/alerts | python3 -m json.tool | head -30
```
Expected: 두 번째 curl 출력에 `alertname: AppErrorLogSpike` + `state: active` 또는 `firing` 포함.

NOTE: 이 검증은 6분 이상 소요되므로 PR-2C 자동 검증 task에서 선택적. 시간 제약 시 skip하고 운영 환경에서 확인.

### Task 7: 커밋

- [ ] **Step 1: stage + 커밋 (spec/plan docs 함께)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/grafana/provisioning/alerting DEPLOY_AND_OPS.md tests/test_logging_stack.py docs/specs docs/plans && \
  git commit -m "feat(alerting): Loki-based Grafana alert rules (2C)

- config/grafana/provisioning/alerting/contact-points.yaml: default-email placeholder
- config/grafana/provisioning/alerting/policies.yaml: root notification policy
- config/grafana/provisioning/alerting/rules.yaml: 2 rules under folder 'MCP Server' / group 'mcp-logs'
  * HTTP5xxSpike — gunicorn.access status >= 500, rate > 0.5/s for 5 min
  * AppErrorLogSpike — level=ERROR rate > 5/s for 5 min
- DEPLOY_AND_OPS.md: '### 알람 (2C)' with rule table + contact point wiring guide
- tests/test_logging_stack.py: 2 smoke tests (rules + contact point provisioned)
- docs/specs, docs/plans: 2C spec + plan"
```

---

## Self-Review

### Spec coverage
- §2 결정 표 — 모든 키 결정 사항이 Task 1/2/3에 반영 ✓
- §3 알람 룰 정의 — Task 1 Step 4 rules.yaml 정확 반영 ✓
- §4 컴포넌트 표 — Task 1 (provisioning) + Task 4 (test) + Task 5 (docs) ✓
- §5 스키마 — Task 1 Step 2/3/4 코드 그대로 ✓
- §6 데이터 흐름 — Task 3/6에서 검증 ✓
- §7 엣지 — noDataState=OK, execErrState=Error, IaC overwrite 모두 룰 YAML에 반영 ✓
- §8 테스트 — Task 4 2개 함수 ✓
- §9 롤백 — spec 명시. plan에는 별도 task 불필요 (단일 PR git revert) ✓
- §10 위험 — 스키마 검증은 Task 3 Step 2/3 + Step 3 API 검증으로 잡힘 ✓

### Placeholder 검색
- "TBD", "TODO" — 없음
- 모든 코드/명령/expected output 명시

### Type/명명 일관성
- uid: `mcp-http-5xx-spike`, `mcp-app-error-log-spike` — rules.yaml/test/docs 일관
- contact point name: `default-email` — contact-points.yaml/policies.yaml/test 일관
- folder: `MCP Server` — rules.yaml (기존 dashboard provider와 동일)
- datasource uid: `loki` (PR-C/1차에서 등록)
- 그룹/interval: `mcp-logs`, `1m` 일관
- 임계값: 0.5(/s), 5(/s), for=5m — spec/plan 일관

문제 없음.
