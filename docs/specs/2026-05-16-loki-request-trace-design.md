# Loki Request Trace 설계 — Grafana 대시보드에 request_id 변수/패널 + LogQL helper 문서

- 작성일: 2026-05-16
- 위치: spec 2B (이전 2A `2026-05-16-app-correlation-logging-design.md`의 후속)
- 범위: 2A가 만든 `request_id` 본문 필드를 Grafana에서 1-클릭으로 추적 가능하게 한다. 대시보드 변수 1개 + 신규 패널 1개 + 운영 가이드 추가.
- 비범위: 알람(2C), Tempo(2D), 자동 정규 추출(label 변환 — 카디널리티 폭발 위험으로 의도적 회피)

## 1. 목적
- 사용자가 응답 헤더 `X-Request-Id` 값을 받아 Grafana 대시보드에 입력 → 그 요청의 모든 로그(앱/access/audit-mirror) 시간순 표시.
- LogQL `| json | request_id="..."` 패턴을 운영자가 외우지 않고 변수 입력으로 처리.
- 자주 쓰는 LogQL 헬퍼 4종을 `DEPLOY_AND_OPS.md`에 명시.

## 2. 결정
| 항목 | 결정 |
|---|---|
| 변수 타입 | `textbox` (빈 값 허용 — 미입력 시 패널은 빈 결과) |
| 변수 이름 | `request_id` |
| 신규 패널 위치 | 4번째 (기존 3개 아래, gridPos y=32) |
| 신규 패널 타입 | `logs` (정렬 ascending — 시간순 흐름) |
| line_format | `"{{.ts}} [{{.logger}}] {{.msg}}"` (logger와 msg를 한눈에) |
| 기존 3개 패널 | 변경 없음 (회귀 0) |
| dashboard.version | 1 → 2 |
| dashboard.uid | `unified-logs` (변경 없음) |

## 3. 컴포넌트 / 파일

### 수정
| 파일 | 변경 |
|---|---|
| `config/grafana/dashboards/unified-logs.json` | `templating.list`에 `request_id` 텍스트박스 추가. `panels`에 4번째 패널 `Request trace` 추가. `version`을 2로 |
| `DEPLOY_AND_OPS.md` | 기존 "통합 로그 (Loki + Alloy)" 섹션 끝에 "### 요청 단위 추적 (request_id)" 추가. LogQL helper 4종 |
| `tests/test_logging_stack.py` | `test_unified_logs_dashboard_present`의 `len(dash["panels"]) == 3` → `== 4`. 신규 검증: 패널 중 `title == "Request trace"` 1개, 변수 중 `name == "request_id"` 존재 |

## 4. dashboard JSON 변경 상세

### 4.1 `templating.list`에 추가 (기존 service, search 다음)
```json
{
  "name": "request_id",
  "type": "textbox",
  "label": "request_id",
  "current": { "value": "", "text": "" },
  "description": "한 요청의 모든 로그를 추적. 응답 헤더 X-Request-Id 값 입력"
}
```

### 4.2 `panels`에 4번째 패널 추가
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
- `request_id`가 빈 값이면 `request_id=""` 필터가 모든 JSON 라인 중 `request_id` 필드 없는 것만 매칭 → 결과 거의 비어있음 (의도된 동작 — 사용자가 값 입력 전까지 패널이 시끄럽지 않음).
- 값 입력 시 정확 매칭. service 변수도 동시 적용 → 특정 서비스로 좁힐 수 있음.

## 5. DEPLOY_AND_OPS.md 추가 (요약)

기존 "## 통합 로그 (Loki + Alloy)" 섹션 끝(롤백 다음)에 추가:
```markdown
### 요청 단위 추적 (request_id, 2A 이후)

응답 헤더 `X-Request-Id` 값을 Grafana 대시보드 "Unified Logs" 의 `request_id` 변수에 입력하면 그 요청의 모든 로그가 4번째 패널 "Request trace"에 시간순으로 표시된다.

자주 쓰는 LogQL:

| 목적 | 쿼리 |
|---|---|
| 한 요청 전체 동선 | `{project="mcp-server-howto"} \| json \| request_id="<id>"` |
| 에러 라인만 요청 ID와 함께 | `{project="mcp-server-howto"} \| json \| level="ERROR" \| line_format "{{.request_id}} {{.logger}}: {{.msg}}"` |
| 1초 초과 access 라인 | `{project="mcp-server-howto", service="mcp-server"} \| json \| logger="gunicorn.access" \| duration_ms > 1000` |
| 특정 status 코드 (예: 5xx) | `{project="mcp-server-howto", service="mcp-server"} \| json \| logger="gunicorn.access" \| status >= 500` |

주의:
- `__error__=""` 필터를 LogQL 끝에 붙이지 않으면 plain text 잔존 라인이 결과 오염 가능 → JSON 본문 쿼리에는 권장.
- `request_id`는 라벨이 아닌 본문 필드 — Loki 인덱스를 폭발시키지 않음. label_values()로 자동완성은 안 됨 (의도).
```

## 6. 테스트 변경

`tests/test_logging_stack.py::test_unified_logs_dashboard_present`:
- `assert len(dash["panels"]) == 3` → `assert len(dash["panels"]) == 4`
- 추가:
  ```python
  titles = {p["title"] for p in dash["panels"]}
  assert "Request trace" in titles
  var_names = {v["name"] for v in dash["templating"]["list"]}
  assert "request_id" in var_names
  ```

## 7. 데이터 흐름
1. 클라이언트가 요청 → 응답 헤더 `X-Request-Id: abc-123` 받음 (2A 동작).
2. 운영자가 Grafana 대시보드 열고 `request_id=abc-123` 입력.
3. Panel 4 "Request trace" 즉시 갱신 → `{project=...} | json | request_id="abc-123" | line_format ...` 실행.
4. 결과: 해당 요청의 app/access/audit 로그가 시간순으로 한 화면.

## 8. 에러/엣지케이스
| 상황 | 처리 |
|---|---|
| `request_id` 빈 값 | 패널이 거의 빈 결과 (의도) |
| `request_id` 값에 LogQL 특수문자(`"` 등) | textbox 입력 그대로 쿼리에 삽입 → 깨질 수 있음. 정상 사용에서는 `^[A-Za-z0-9_-]{1,64}$` 형식이므로 무관. UI 검증 별도 안 함 |
| service 변수와 조합 | service=All + request_id=X → 모든 서비스 중 매칭 (정상). service=mcp-server + request_id=X → 한 서비스로 좁힘 |
| 14일 retention 초과한 옛 request_id | Loki에 없음. 패널 비어있음 (의도) |

## 9. 롤백
- `git revert` 한 번. dashboard.json + DEPLOY_AND_OPS.md + 테스트 한 파일만 영향.
- Grafana는 30초 내 자동 reload (provider updateIntervalSeconds=30) — 추가 작업 없음.

## 10. 위험
| 위험 | 완화 |
|---|---|
| Grafana schemaVersion 39 호환성 | 기존 dashboard와 같은 schemaVersion 사용 — 회귀 0 |
| `| json` parser가 일부 plain 라인에서 `__error__` 라벨 부착 | 쿼리에 `__error__=""` 필터 명시 (M5/2A 권장 패턴 동일) |
| label_values()로 request_id 자동완성 없음 | 의도된 결정 (라벨 카디널리티 보호) — 문서로 안내 |

## 11. 다음 이터레이션 후보
- **2C 알람** — 5xx 급증, error rate, audit insert 실패
- **2D Tempo + OTel** — distributed tracing, request_id ↔ trace_id 정렬
- 본 spec의 후속으로 mcp_request_id (FastMCP per-call) 별도 표시 추가 가능
