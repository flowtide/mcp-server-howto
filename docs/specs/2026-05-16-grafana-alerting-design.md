# Grafana Alerting 설계 — Loki 기반 운영 알람 (2C)

- 작성일: 2026-05-16
- 위치: spec 2C (이전 2A `2026-05-16-app-correlation-logging-design.md`, 2B `2026-05-16-loki-request-trace-design.md`의 후속)
- 범위: 2A의 JSON access log + 앱 로그를 기반으로 Loki LogQL 알람 2종을 Grafana Alerting provisioning으로 추가한다. 기존 Prometheus alert_rules.yml은 그대로 유지.
- 비범위: Alertmanager 도입, Loki ruler, Slack/Email webhook 실제 연결, 분산 트레이싱(2D)

## 1. 목적과 비목적

### 목적
- 운영자가 5xx 급증·앱 에러 폭증을 Grafana Alerting UI에서 자동으로 보고, 차후 contact point만 wiring하면 알림 채널로 라우팅.
- 1차/2A에서 만든 인프라(Grafana + Loki + JSON 로그)를 알람 채널로 확장.
- 알람 정의를 코드(provisioning YAML)로 관리.

### 비범위
- **Alertmanager 도입 안 함** (Grafana Alerting이 내장 alertmanager 기능 제공).
- **contact point 실제 wiring 안 함** — placeholder만 정의, 사용자 배포 시 Slack/Email 등 환경별로 연결.
- **Loki ruler 사용 안 함** — Grafana Alerting이 LogQL을 1급 datasource로 지원하므로 중복.
- 기존 Prometheus 룰(`config/alert_rules.yml`) 변경 안 함.

## 2. 결정
| 항목 | 결정 | 이유 |
|---|---|---|
| Wiring 방식 | Grafana Alerting (`provisioning/alerting/`) | Grafana 이미 배포됨. Alertmanager 추가 의존성 없음 |
| Datasource | Loki (uid=loki) | 2A의 JSON 로그가 source of truth |
| 알람 룰 개수 | 2개 (5xx rate, app ERROR rate) | YAGNI. 추가는 후속 spec |
| 룰 평가 주기 | 60s | Grafana 기본값 |
| Pending duration (`for`) | 5분 | 일시 spike 무시 (false positive 감소) |
| Folder | "MCP Server" (기존 dashboard provider와 동일) | 추가 폴더 없이 한곳에 집중 |
| Contact point | `default-email` placeholder (수신자 비어있음) | 사용자가 실제 환경에서 wiring 전제. Grafana Alerting UI에서 fire 상태는 확인 가능 |
| Notification policy | default root만 사용 | 단순화 |

## 3. 알람 룰

### 3.1 HTTP5xxSpike
- **목적**: gunicorn access log에서 status >= 500 비율이 5분 누적 평균 0.5/s 초과
- **LogQL**: `sum(rate({project="mcp-server-howto", service="mcp-server"} | json | __error__="" | logger="gunicorn.access" | status >= 500 [5m]))`
- **임계값**: `> 0.5`
- **`for`**: 5m
- **severity label**: `warning`
- **annotations.summary**: `HTTP 5xx rate above 0.5 req/s for 5 min`
- **annotations.description**: `Grafana Explore: {project="mcp-server-howto"} | json | logger="gunicorn.access" | status >= 500`

### 3.2 AppErrorLogSpike
- **목적**: 앱 ERROR 로그가 5분 누적 평균 5/s 초과 (개별 예외 폭증)
- **LogQL**: `sum(rate({project="mcp-server-howto", service="mcp-server"} | json | __error__="" | level="ERROR" [5m]))`
- **임계값**: `> 5`
- **`for`**: 5m
- **severity label**: `warning`
- **annotations.summary**: `App ERROR log rate above 5/s for 5 min`
- **annotations.description**: `Grafana Explore: {project="mcp-server-howto"} | json | level="ERROR"`

## 4. 컴포넌트 / 파일

### 신규
| 파일 | 역할 |
|---|---|
| `config/grafana/provisioning/alerting/contact-points.yaml` | `default-email` placeholder 1개 (수신자 비어있음 — fire 상태만 기록) |
| `config/grafana/provisioning/alerting/policies.yaml` | root notification policy → `default-email` |
| `config/grafana/provisioning/alerting/rules.yaml` | 2개 알람 룰 (HTTP5xxSpike, AppErrorLogSpike). Folder = "MCP Server", Group = "mcp-logs", Interval = 60s |

### 수정
| 파일 | 변경 |
|---|---|
| `DEPLOY_AND_OPS.md` | 기존 "## 통합 로그 (Loki + Alloy)" 섹션 끝(2B "요청 단위 추적" 다음)에 "### 알람 (2C)" subsection 추가. 룰 2종 표 + Grafana UI 확인 경로 + 실제 contact point wiring 가이드 |
| `tests/test_logging_stack.py` | `test_alert_rules_provisioned` 추가 — Grafana API로 rule uid 2개 존재 확인 |

## 5. 인터페이스 (Grafana provisioning YAML 스키마)

### 5.1 contact-points.yaml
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
주: `example.invalid`는 RFC 2606 reserved TLD — 실 발송 안 됨. fire 상태는 Grafana UI에서 가시.

### 5.2 policies.yaml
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

### 5.3 rules.yaml (요지 — full schema는 plan에)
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
            relativeTimeRange: { from: 300, to: 0 }
            model:
              expr: 'sum(rate({project="mcp-server-howto", service="mcp-server"} | json | __error__="" | logger="gunicorn.access" | status >= 500 [5m]))'
              refId: A
              queryType: range
          - refId: B
            datasourceUid: __expr__
            model: { type: reduce, reducer: last, expression: A, refId: B }
          - refId: C
            datasourceUid: __expr__
            model:
              type: threshold
              conditions:
                - evaluator: { type: gt, params: [0.5] }
                  operator: { type: and }
                  query: { params: [B] }
                  reducer: { type: last, params: [] }
              expression: B
              refId: C
        noDataState: OK
        execErrState: Error
        for: 5m
        annotations:
          summary: "HTTP 5xx rate above 0.5 req/s for 5 min"
          description: 'Grafana Explore: {project="mcp-server-howto"} | json | logger="gunicorn.access" | status >= 500'
        labels: { severity: warning }
      - uid: mcp-app-error-log-spike
        title: AppErrorLogSpike
        condition: C
        data:
          - refId: A
            datasourceUid: loki
            relativeTimeRange: { from: 300, to: 0 }
            model:
              expr: 'sum(rate({project="mcp-server-howto", service="mcp-server"} | json | __error__="" | level="ERROR" [5m]))'
              refId: A
              queryType: range
          - refId: B
            datasourceUid: __expr__
            model: { type: reduce, reducer: last, expression: A, refId: B }
          - refId: C
            datasourceUid: __expr__
            model:
              type: threshold
              conditions:
                - evaluator: { type: gt, params: [5] }
                  operator: { type: and }
                  query: { params: [B] }
                  reducer: { type: last, params: [] }
              expression: B
              refId: C
        noDataState: OK
        execErrState: Error
        for: 5m
        annotations:
          summary: "App ERROR log rate above 5/s for 5 min"
          description: 'Grafana Explore: {project="mcp-server-howto"} | json | level="ERROR"'
        labels: { severity: warning }
```

## 6. 데이터 흐름
1. 60초마다 Grafana scheduler가 룰 평가 → Loki에 LogQL `query_range` 호출 (refId A).
2. Reduce(last) → 단일 숫자 (refId B).
3. Threshold(B > 임계값) → 0 또는 1 (refId C, condition).
4. C=1이 5분 연속 → 알람 `Firing` 상태.
5. Notification policy가 `default-email` contact point로 전달 → Email 발송 시도 (placeholder라 실패, 그러나 Grafana UI에 fire 기록).
6. 사용자는 Grafana → Alerting → Alert rules 화면에서 상태 확인.

## 7. 에러/엣지케이스
| 상황 | 처리 |
|---|---|
| Loki 다운 | 룰 평가가 `Error` 상태 → `execErrState: Error`로 알람 자체 발생 (운영자가 stack 점검 신호) |
| 로그 데이터 없음 (No Data) | `noDataState: OK` → 알람 발생 안 함 (정상) |
| Grafana 재시작 | provisioning이 룰을 재로드 — uid 기반 ID-stable |
| 사용자가 UI에서 수동 수정 | provisioning이 다음 reload(restart 시)에 덮어씀 — IaC 원칙 유지 |
| `__error__=""` 빠뜨림 | plain text 잔존 라인이 parse 실패 → 결과에 노이즈 가능. 룰 expr에 명시 포함 |

## 8. 테스트
**Integration (`tests/test_logging_stack.py` 확장)**
- `test_alert_rules_provisioned`:
  - `GET /api/v1/provisioning/alert-rules` (Grafana provisioned alert rules API)
  - 응답에 uid `mcp-http-5xx-spike`, `mcp-app-error-log-spike` 둘 다 존재
  - `condition: C`, `for: 5m` 검증 (1개만 sampling)
- `test_alert_contact_point_provisioned`:
  - `GET /api/v1/provisioning/contact-points`
  - `default-email` 이름 존재

## 9. 롤백
- `git revert` 한 번. provisioning YAML 3개 + DEPLOY_AND_OPS + 테스트 변경 한 파일.
- Grafana는 restart 시 사라진 룰을 자동 제거. (단, 이미 fire 중인 알람 인스턴스는 UI에서 silence 후 제거.)

## 10. 위험
| 위험 | 완화 |
|---|---|
| Grafana 11.x alert provisioning 스키마 미세 차이 (datasourceUid, relativeTimeRange field 이름 등) | plan 실행 시 Grafana 공식 docs 교차검증. 검증은 Grafana logs (`docker compose logs grafana`)에서 provisioning 오류 메시지 확인 |
| `default-email` 발송 실패가 Grafana logs에 warning spam | placeholder 주소가 RFC 2606 invalid — 발송 시도가 즉시 SMTP 단계에서 실패. SMTP server 설정 자체 없으므로 더 일찍 실패 (warning 1줄/주기) |
| 임계값(0.5/s, 5/s)이 현 환경에 너무 민감/둔감 | dev 트래픽 거의 0 → 실제 fire 가능성 낮음. 운영 환경에서 baseline 보고 조정 안내 (DEPLOY_AND_OPS에 명시) |
| folder "MCP Server" 미존재 | dashboard provider가 이미 생성 — 이미 존재. fresh install에서는 dashboards가 먼저 provisioning되어야 alerting이 folder 사용 가능. provisioning 순서: datasources → dashboards → alerting (Grafana 기본 순서) |
| Loki에 데이터가 너무 적어 rate가 0 → No Data | noDataState=OK로 알람 fire 안 함 (정상). 실제 운영에서는 로그가 충분 |

## 11. 다음 이터레이션 후보
- **2D Tempo + OTel** distributed tracing
- contact point 실제 wiring 가이드 PR (Slack/Email/Webhook 환경별)
- Prometheus 기반 추가 룰 (예: redis/postgres latency burn rate)
- Loki ruler 도입 (Alertmanager 함께 — 멀티-tenant 시 유리)
