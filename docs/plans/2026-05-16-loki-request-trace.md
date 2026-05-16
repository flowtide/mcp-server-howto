# Loki Request Trace Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 2A가 만든 `request_id` 본문 필드를 Grafana 대시보드에서 1-클릭(textbox 입력)으로 추적 가능하게 한다.

**Architecture:** `config/grafana/dashboards/unified-logs.json`에 `request_id` textbox 변수 + 4번째 "Request trace" 패널(logs, ascending, line_format) 추가. provisioning이 30초 내 자동 reload. `DEPLOY_AND_OPS.md`에 LogQL helper 4종. smoke 테스트 갱신 (패널 수 + 변수 검증).

**Tech Stack:** Grafana 11.x, LogQL `| json` parser, Loki 3.2.x, provisioning.

**Spec:** `docs/specs/2026-05-16-loki-request-trace-design.md`

---

## File Structure

### Modified files
- `config/grafana/dashboards/unified-logs.json` — `templating.list`에 `request_id` 추가, `panels`에 패널 4 추가, `version` 1→2
- `DEPLOY_AND_OPS.md` — "### 요청 단위 추적 (request_id)" subsection + LogQL 4종 표
- `tests/test_logging_stack.py` — `test_unified_logs_dashboard_present`의 panel count assertion 갱신 + Request trace/request_id 존재 검증

### No new files
설정/문서/테스트 변경뿐. 단일 PR.

---

## PR-2B: dashboard 변수 + 패널 + 운영문서 + 테스트

### Task 1: smoke 테스트 갱신 (TDD — 먼저 FAIL 확인)

**Files:**
- Modify: `tests/test_logging_stack.py` (`test_unified_logs_dashboard_present` 함수만)

- [ ] **Step 1: 현재 함수 본문 확인**

Run:
```bash
sed -n '/def test_unified_logs_dashboard_present/,/^def /p' /home/gnew/src/mcp-server-howto/tests/test_logging_stack.py
```

- [ ] **Step 2: 함수 본문 교체 (패널 4 + request_id 변수 검증 추가)**

`tests/test_logging_stack.py`의 `test_unified_logs_dashboard_present` 함수 전체를 다음으로 교체:
```python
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
```

- [ ] **Step 3: 테스트 실행 → FAIL 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_stack.py::test_unified_logs_dashboard_present -v
```
Expected: FAILED with `assert 3 == 4` (현재 패널 3개).

### Task 2: dashboard JSON 갱신

**Files:**
- Modify: `config/grafana/dashboards/unified-logs.json`

- [ ] **Step 1: `templating.list` 끝에 `request_id` 추가**

`config/grafana/dashboards/unified-logs.json`의 `templating.list` 배열에서 마지막 항목(`search`) 다음에 추가:
```json
{
  "name": "request_id",
  "type": "textbox",
  "label": "request_id",
  "current": { "value": "", "text": "" },
  "description": "한 요청의 모든 로그를 추적. 응답 헤더 X-Request-Id 값 입력"
}
```

- [ ] **Step 2: `panels`에 4번째 패널 추가**

`panels` 배열 끝에 추가:
```json
{
  "id": 4,
  "title": "Request trace",
  "type": "logs",
  "datasource": { "type": "loki", "uid": "loki" },
  "gridPos": { "h": 12, "w": 24, "x": 0, "y": 32 },
  "options": {
    "showTime": true,
    "wrapLogMessage": true,
    "sortOrder": "Ascending",
    "dedupStrategy": "none",
    "prettifyLogMessage": false
  },
  "targets": [
    {
      "expr": "{project=\"mcp-server-howto\", service=~\"$service\"} | json | __error__=\"\" | request_id=\"$request_id\" | line_format \"{{.ts}} [{{.logger}}] {{.msg}}\"",
      "refId": "A"
    }
  ]
}
```

- [ ] **Step 3: `version` 1 → 2**

`"version": 1` 라인을 `"version": 2`로.

- [ ] **Step 4: JSON 문법 검증**

Run:
```bash
python3 -m json.tool /home/gnew/src/mcp-server-howto/config/grafana/dashboards/unified-logs.json > /dev/null
```
Expected: 0 종료, 출력 없음.

- [ ] **Step 5: 30초 대기 (provider updateIntervalSeconds=30)**

Run:
```bash
sleep 35
```

- [ ] **Step 6: 테스트 재실행 → PASS 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_stack.py -v
```
Expected: 5 PASSED.

### Task 3: DEPLOY_AND_OPS.md 추가

**Files:**
- Modify: `DEPLOY_AND_OPS.md` (기존 "## 통합 로그 (Loki + Alloy)" 섹션 끝에 append)

- [ ] **Step 1: 기존 섹션 마지막 라인 확인**

Run:
```bash
sed -n '/## 통합 로그/,$p' /home/gnew/src/mcp-server-howto/DEPLOY_AND_OPS.md | tail -10
```

- [ ] **Step 2: 섹션 끝 (다음 `##` 직전, 혹은 파일 끝)에 다음 markdown append**

```markdown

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
```

### Task 4: 종단 검증 (end-to-end)

- [ ] **Step 1: 알려진 marker로 요청 후 Grafana API로 Request trace 패널 expr 검증**

Run:
```bash
MARKER="2B_TRACE_$(date +%s)"
curl -sI -H "X-Request-Id: ${MARKER}" http://localhost:18000/healthz > /dev/null
sleep 8
END_NS=$(date +%s%N); START_NS=$((END_NS - 300000000000))
curl -s -u admin:'Grafana@2024!' -G \
  --data-urlencode "query={project=\"mcp-server-howto\", service=~\".+\"} | json | __error__=\"\" | request_id=\"${MARKER}\" | line_format \"{{.ts}} [{{.logger}}] {{.msg}}\"" \
  --data-urlencode "start=$START_NS" --data-urlencode "end=$END_NS" \
  http://localhost:13000/api/datasources/proxy/uid/loki/loki/api/v1/query_range \
  | python3 -c "import sys,json;d=json.load(sys.stdin);r=d['data']['result'];lines=sum(len(s['values']) for s in r);print(f'streams={len(r)} lines={lines}')"
```
Expected: `streams >= 1 lines >= 1` (gunicorn.access + app log line for the same marker).

### Task 5: 커밋

- [ ] **Step 1: 변경 파일 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && git status --short
```

- [ ] **Step 2: 커밋 (spec/plan docs 함께)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add config/grafana/dashboards/unified-logs.json DEPLOY_AND_OPS.md tests/test_logging_stack.py docs/specs docs/plans && \
  git commit -m "feat(logging): request_id trace panel + LogQL helpers (2B)

- config/grafana/dashboards/unified-logs.json:
  * + textbox variable 'request_id'
  * + 4th 'Request trace' panel (logs, ascending, line_format)
  * version 1 -> 2
- DEPLOY_AND_OPS.md: '### 요청 단위 추적 (request_id)' with 4 LogQL helpers
- tests/test_logging_stack.py: assert panel count 4 + Request trace + request_id var
- docs/specs/2026-05-16-loki-request-trace-design.md: 2B spec
- docs/plans/2026-05-16-loki-request-trace.md: 2B plan"
```

---

## Self-Review

### Spec coverage
- §2 결정 표 — Task 2가 정확히 반영 ✓
- §3 컴포넌트 표 — Task 1/2/3가 각 파일 변경 ✓
- §4 dashboard JSON 상세 — Task 2 Step 1/2/3 ✓
- §5 DEPLOY_AND_OPS 추가 — Task 3 ✓
- §6 테스트 변경 — Task 1 ✓
- §7 데이터 흐름 — Task 4 종단 검증 ✓
- §8 엣지 — `__error__=""` 필터 LogQL에 포함됨, request_id 빈 값 의도 동작은 Task 4의 양성 경로로 보강 ✓
- §9 롤백 — spec에 명시 (단일 PR이라 plan별 task 불필요) ✓
- §10 위험 — 모두 LogQL/JSON 패턴으로 흡수 ✓

### Placeholder 검색
- "TBD", "TODO" — 없음
- 코드/명령 완전성 — JSON snippets, sed/bash 명령, expected output 모두 명시

### Type/명명 일관성
- 변수명: `request_id` (textbox) — dashboard JSON / test / docs 모두 동일
- 패널 제목: "Request trace" — dashboard JSON / test / docs 모두 동일
- panel id: 4 (기존 1/2/3 충돌 없음)
- dashboard uid: `unified-logs` (불변)
- datasource uid: `loki` (불변)

문제 없음.
