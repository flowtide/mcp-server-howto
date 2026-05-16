# 앱 Correlation Logging 설계 — python-json-logger + X-Request-Id

- 작성일: 2026-05-16 (rev2: REVIEW-2의 3H/8M/3L 반영)
- 위치: 다음 이터레이션 spec 2A (이전 1차 spec `2026-05-16-unified-logging-loki-design.md` §9의 후속)
- 범위: 앱 코드/Dockerfile 변경으로 JSON 구조화 로깅 + 요청 단위 correlation ID를 도입한다. Loki 수집기/대시보드는 1차에서 이미 완료.
- 비범위: Loki 라벨화(spec 2B), 알람 룰(2C), 분산 트레이싱(2D).

## 0. 변경 사유 (rev2)
- `python-json-logger==3.3.0` 실측: `%(asctime)s.%(msecs)03d` 패턴은 `ts`에 ms 포함되지 않고 `msecs` 별도 필드가 생긴다 → `formatTime` 오버라이드로 ts 직접 합성.
- Starlette `BaseHTTPMiddleware`는 contextvars 상향 전파 제약(공식 문서 명시) + finally에서 reset 후 헤더 세팅 시 예외 경로 누락 → **pure ASGI middleware + send wrapper**로 변경.
- gunicorn access log를 JSON으로 emit 시 uvicorn.access와 중복 가능 → 명시적 disable + propagate=False.
- 카디널리티/검증/엣지케이스 8건 함께 반영.

## 1. 목적과 비목적

### 목적
- 한 HTTP 요청에서 발생한 모든 로그(앱 logger, audit 이벤트, gunicorn access)를 하나의 `request_id`로 묶어 Loki에서 join 가능하게 한다.
- 모든 로그 라인을 JSON 한 줄로 출력해 LogQL `| json | __error__="" | request_id="..."` 형태로 본문 필드를 검색 가능하게 한다.
- 기존 logger 호출 API(`logging.getLogger(__name__)` + `.info/.error/.exception`)는 그대로 두어 침습을 최소화한다.

### 비범위
- Loki에서 request_id를 **라벨**로 만들기 (카디널리티 폭발 위험). 본문 필드로만 보관, LogQL `| json` 추출 사용.
- 5xx 알람, 에러율 알람 (spec 2C).
- Tempo + OTel 분산 트레이싱 (spec 2D).
- structlog 도입 (의존성은 deps에 남기되 미사용 유지; 향후 별도 spec).
- gunicorn.error/master 로그까지 JSON으로 통일 (이번엔 worker/app/access만 — L1 명시).

## 2. 결정 사항 (요약)
| 항목 | 결정 | 이유 |
|---|---|---|
| 로깅 라이브러리 | `python-json-logger>=3.2,<4` | 침습 0 (stdlib logging API 그대로) |
| Middleware 타입 | **Pure ASGI middleware** (`__call__(scope, receive, send)`) | BaseHTTPMiddleware의 contextvar 전파 제약/스트리밍 호환성 회피 (H2) |
| 헤더 주입 시점 | `http.response.start` send wrapper에서 응답 헤더 삽입 → 그 다음 contextvar reset | 예외/500 경로에서도 헤더 누락 없음 (H3) |
| request_id 출처 | inbound `X-Request-Id` 헤더 (sanitize) OR `uuid4().hex` | 외부 게이트웨이 trace와 연계 가능 + 자체 생성 fallback |
| 헤더 sanitize 규칙 | 정규식 `^[A-Za-z0-9_-]{1,64}$` | 로그 injection 차단, UUID/짧은 ID 모두 허용 |
| 로그 표면 | 앱 worker logger + gunicorn.access | gunicorn.error/master는 비범위 (L1) |
| 전파 메커니즘 | Python `contextvars.ContextVar` | asyncio task 간 자동 상속. **Pool worker/background task는 별도 규칙** (M4) |
| MCP `Context.request_context.request_id` | 사용 안 함 (contextvar가 source of truth) | 이중 출처로 인한 일관성 깨짐 방지. MCP JSON-RPC id는 별도 수집 안 함 (L2) |
| access log 출력기 | gunicorn 커스텀 `glogging.Logger` 서브클래스, `super().access()` **미호출** + `uvicorn.access` propagate=False | 중복 출력 방지 (M3) |
| ts 포맷 | `formatTime` 오버라이드로 `YYYY-MM-DDTHH:MM:SS.mmmZ` 직접 합성 | datefmt+msecs 합성 불가 (H1) |

## 3. 아키텍처

```
inbound HTTP (with or without X-Request-Id)
        │
        ▼
[ASGI app entry]
        │
        ▼  RequestIdASGIMiddleware (pure ASGI, NEW)
        │    ├─ scope[http] 인 경우만 처리 (lifespan/websocket pass-through)
        │    ├─ sanitize 헤더 OR uuid4().hex
        │    ├─ token = request_id_var.set(rid)
        │    ├─ send' = wrap(send): http.response.start 이벤트에서 헤더 inject 후 forward
        │    ├─ try: await app(scope, receive, send')
        │    └─ finally: request_id_var.reset(token)
        │
        ▼
[FastMCP routes / /healthz / /metrics / ...]
        │
        ▼  (asyncio task 내부 — contextvar 자동 상속)
[app.tools / app.audit / asyncpg / redis ...]
        │
        ▼
[Python logger — python-json-logger + RequestIdFilter + UTC formatTime]
        │
        ▼  stdout (JSON line)
[Docker json-file] → [Alloy] → [Loki]
        ▲
        │  gunicorn access log (커스텀 glogger → JSON, 같은 스키마)
```

## 4. 컴포넌트 / 파일

### 신규
| 파일 | 역할 |
|---|---|
| `app/context.py` | `request_id_var: ContextVar[str \| None]` + `get_request_id()`, `set_request_id(v)`, `clear_request_id()` 헬퍼 |
| `app/logging_config.py` | `setup_logging()`: handler reset → `StreamHandler(stdout)` + `UtcMillisJsonFormatter` (사용자 정의 서브클래스, formatTime 오버라이드 + process_log_record로 None 필드 제거) + `RequestIdFilter` 등록. `uvicorn.access.disabled=True` 및 `gunicorn.error` propagate 설정 명시. 멱등 호출 보장 |
| `app/middleware/__init__.py` | 빈 패키지 마커 |
| `app/middleware/request_id.py` | Pure ASGI middleware `RequestIdASGIMiddleware`. lifespan/websocket scope는 그대로 통과. http scope에서만 sanitize/contextvar.set/send wrapper |
| `app/gunicorn_logger.py` | `gunicorn.glogging.Logger` 서브클래스 `JsonAccessLogger`: `access()` 오버라이드, `super().access()` 미호출, `{x-request-id}o`/`HTTP_X_REQUEST_ID` lowercase iteration fallback으로 request_id 추출, JSON 한 줄 emit |

### 수정
| 파일 | 변경 |
|---|---|
| `app/main.py` | `logging.basicConfig(...)` 삭제 → `setup_logging()` 호출 (Starlette app 생성 이전). `app = Starlette(...)` 다음 `app.add_middleware(RequestIdASGIMiddleware)` |
| `app/audit.py` | request_id 출처를 `Context.request_context.request_id` → `get_request_id() or str(uuid.uuid4())`. 모듈 docstring의 `stdout(structlog)` → `stdout(python-json-logger JSON)` |
| `Dockerfile` | gunicorn 명령에 `--logger-class app.gunicorn_logger.JsonAccessLogger` 추가. `--access-logfile -` 유지 (커스텀 클래스도 stdout 출력) |
| `pyproject.toml` | `python-json-logger>=3.2,<4` 추가 |

## 5. 인터페이스 정의

### 5.1 `app/context.py`
```python
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

def get_request_id() -> str | None:
    return request_id_var.get()

def set_request_id(value: str) -> object:
    """Returns a token for reset()."""
    return request_id_var.set(value)

def clear_request_id(token) -> None:
    request_id_var.reset(token)
```

### 5.2 `app/middleware/request_id.py` — Pure ASGI (H2/H3/M1 반영)
```python
import re
import uuid
from collections.abc import Awaitable, Callable, MutableMapping

from app.context import request_id_var

HEADER_BYTES = b"x-request-id"
PATTERN = re.compile(rb"^[A-Za-z0-9_-]{1,64}$")

class RequestIdASGIMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(
        self,
        scope: MutableMapping,
        receive: Callable[[], Awaitable[MutableMapping]],
        send: Callable[[MutableMapping], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw = b""
        for name, value in scope.get("headers", []):
            if name == HEADER_BYTES:
                raw = value
                break
        rid_bytes = raw if PATTERN.fullmatch(raw) else uuid.uuid4().hex.encode("ascii")
        rid = rid_bytes.decode("ascii")

        token = request_id_var.set(rid)

        async def send_wrapper(message: MutableMapping) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                # remove any existing X-Request-Id (case-insensitive) and append ours
                headers = [(k, v) for (k, v) in headers if k.lower() != HEADER_BYTES]
                headers.append((HEADER_BYTES, rid_bytes))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            request_id_var.reset(token)
```
- **send wrapper가 contextvar reset 전에 동작**하므로 예외 경로/500에서도 헤더와 access log가 정상.
- 스트리밍/SSE 응답에서도 `http.response.start` 한 번 발생 → 안전.

### 5.3 `app/logging_config.py` — formatter 핵심 (H1/M6/M7 반영)
```python
import logging
import sys
import time
from datetime import datetime, timezone
from pythonjsonlogger.json import JsonFormatter

from app.context import get_request_id

class UtcMillisJsonFormatter(JsonFormatter):
    def formatTime(self, record, datefmt=None):  # type: ignore[override]
        # ISO8601 UTC with milliseconds, e.g. 2026-05-16T08:01:55.848Z
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(record.msecs):03d}Z"

    def process_log_record(self, log_record):  # type: ignore[override]
        # Strip None values (e.g., request_id when contextvar unset)
        # and drop the noisy 'msecs' top-level (already merged into ts).
        log_record.pop("msecs", None)
        return {k: v for k, v in log_record.items() if v is not None}

class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()  # may be None — formatter strips
        return True

def setup_logging(level: str = "INFO") -> None:
    """Idempotent. Replaces root handlers + tames uvicorn.access."""
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)

    handler = logging.StreamHandler(sys.stdout)
    fmt = UtcMillisJsonFormatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s %(request_id)s",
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
    root.addHandler(handler)
    root.setLevel(level)

    # Avoid double-emit of HTTP access lines (custom gunicorn logger emits JSON).
    uv_access = logging.getLogger("uvicorn.access")
    uv_access.handlers = []
    uv_access.propagate = False
    uv_access.disabled = True

    # uvicorn.error and gunicorn.error stay textual on stderr by default; we
    # let them propagate to root so they also become JSON.
    for name in ("uvicorn.error", "gunicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
```
- `request_id` 필드는 None일 때 `process_log_record`에서 키 자체 제거 (M6).
- exception/traceback: `python-json-logger`의 기본 `exc_info` 처리는 단일 문자열 → JSON 한 줄 유지. 별도 `exc_info_as_array` 같은 옵션은 사용 안 함. 멀티라인 트레이스백은 `\n` 포함된 한 문자열로 emit → Loki `| json` parser에 호환 (M7).

### 5.4 `app/gunicorn_logger.py` (M2/M3/M5 반영)
```python
import json
import logging
import sys

from gunicorn import glogging

class JsonAccessLogger(glogging.Logger):
    def setup(self, cfg):
        super().setup(cfg)
        # Force access_log to a single stdout JSON stream; no plain formatter.
        for h in list(self.access_log.handlers):
            self.access_log.removeHandler(h)
        handler = logging.StreamHandler(sys.stdout)
        # Pass-through formatter: our access() method writes pre-serialized JSON.
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.access_log.addHandler(handler)
        self.access_log.propagate = False

    def access(self, resp, req, environ, request_time):
        # Pull request_id from response header (case-insensitive); resp may be
        # gunicorn's Response wrapper.
        rid = None
        for k, v in getattr(resp, "headers", []) or []:
            if isinstance(k, bytes):
                k = k.decode("latin-1")
            if k.lower() == "x-request-id":
                rid = v.decode("latin-1") if isinstance(v, bytes) else v
                break
        # Fallback: inbound header (if response header somehow missing)
        if rid is None:
            rid = environ.get("HTTP_X_REQUEST_ID")

        payload = {
            "ts": self._utc_iso_ms(),
            "level": "INFO",
            "logger": "gunicorn.access",
            "method": req.method,
            "path": environ.get("RAW_URI", req.path),
            "status": resp.status_code if hasattr(resp, "status_code") else int(str(resp.status).split()[0]),
            "duration_ms": int(request_time.total_seconds() * 1000),
            "bytes": getattr(resp, "sent", 0),
        }
        if rid:
            payload["request_id"] = rid
        self.access_log.info(json.dumps(payload, default=str))

    @staticmethod
    def _utc_iso_ms() -> str:
        from datetime import datetime, timezone
        d = datetime.now(tz=timezone.utc)
        return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"
```
- `super().access()` 미호출 → gunicorn 기본 access formatter와 중복 X (M3).
- `setup()`에서 access_log 핸들러 명시적 reset → uvicorn.access 비활성과 함께 중복 차단.

## 6. 데이터 흐름 (한 요청 예시)
1. 클라이언트 → `POST /mcp` (with `X-Request-Id: abc-123` 또는 없음).
2. `RequestIdASGIMiddleware.__call__`:
   - scope[http] 확인. headers iterate → `abc-123` 추출 → sanitize 통과 → `rid="abc-123"` (혹은 invalid → `uuid4().hex`).
   - `token = request_id_var.set(rid)`.
   - `send_wrapper` 설치.
3. 라우터 → FastMCP tool handler → `await db.fetch(...)` (asyncpg, 같은 asyncio task → contextvar 상속).
4. tool 내부 `logger.info("user fetched", extra={"user_id": 42})`:
   - `RequestIdFilter`가 LogRecord에 `request_id=abc-123` 부착.
   - `UtcMillisJsonFormatter`가 `ts=2026-05-16T08:01:55.848Z` 합성 후 JSON 출력: `{"ts":"...","level":"INFO","logger":"app.tools.customer","msg":"user fetched","user_id":42,"request_id":"abc-123"}`.
5. `audit.record_event(ctx, ...)`:
   - `get_request_id() → "abc-123"`. DB row의 `request_id`와 로그 라인의 `request_id`가 일치.
6. 응답 시작 시 ASGI app이 `http.response.start` 메시지를 send에 전달 → **send_wrapper가 가로채 `X-Request-Id: abc-123` 헤더 주입 후 forward**. 본문 chunk 들은 그대로.
7. ASGI app 종료 후 finally에서 contextvar reset. **(예외 발생 시에도 send wrapper가 already-started 응답에 헤더를 넣었거나, ASGI 서버가 500 응답을 emit할 때 wrapper가 동일 처리)**
8. gunicorn `JsonAccessLogger.access`:
   - `resp.headers`에서 `x-request-id` (lowercase iterate) → `"abc-123"`. JSON 라인 출력.
9. stdout → docker json-file → Alloy → Loki.
10. Grafana Explore: `{project="mcp-server-howto", service="mcp-server"} | json | __error__="" | request_id="abc-123"` → 한 요청의 모든 줄 (app + access + audit).

## 7. 출력 JSON 스키마 (공통 필드)
| 필드 | 타입 | 출처 | 비고 |
|---|---|---|---|
| `ts` | string | `UtcMillisJsonFormatter.formatTime` | `YYYY-MM-DDTHH:MM:SS.mmmZ` 형식, UTC |
| `level` | string | formatter | `INFO/WARNING/ERROR/...` (access도 `INFO`) |
| `logger` | string | formatter | dotted path. 일반: `app.tools.customer` 등. Access: `gunicorn.access` |
| `msg` | string | formatter | 원본 메시지 (access는 자체 payload라 `msg` 키 없음 — `method`/`path`/`status` 사용) |
| `request_id` | string \| absent | filter or access logger | **None일 때 `process_log_record`에서 키 자체 제거** (M6) |
| `exc_info` | string \| absent | python-json-logger 기본 | exception 시 traceback 전체를 한 문자열로 (M7) |
| 사용자 `extra=*` | 자유 | 호출자 | `logger.info(..., extra={...})` 자연 머지 |

Access log 전용 필드: `method`, `path`, `status`, `duration_ms`, `bytes`.

## 8. 에러/엣지케이스 (M4/L3 보강)
| 상황 | 처리 |
|---|---|
| 잘못된 `X-Request-Id` 포맷 (newline, ctrl char, >64자) | 조용히 UUID4 재생성. 4xx 안 냄 |
| 헤더 여러 개 | scope.headers iterate에서 첫 매칭 사용 |
| 미들웨어 실행 전 로그 (앱 startup, gunicorn master init) | contextvar 미설정 → filter가 None 부착 → `process_log_record`에서 키 제거 |
| 응답 처리 중 예외 (500) | send wrapper가 `http.response.start` 발생 시점에 헤더 주입 → 정상. contextvar reset은 finally 보장 |
| `asyncio.create_task(coro)` | 생성 시점 context 자동 복사 → request 종료 후에도 detached task가 같은 request_id 들고 남을 수 있음. **백그라운드 task에서는 task 시작 시 `set_request_id("bg-<uuid>")` 또는 `request_id_var.set(None)` 명시 권장** (L3 — 현재 코드 사용처 없음, 문서로만 경고) |
| `loop.run_in_executor(...)` | 별도 thread → contextvar 자동 복사 안 됨. 현 코드 사용처 없음. `app/logging_config.py` docstring에 경고 명시 |
| asyncpg/redis **connection pool** | connection 객체는 context 보존 안 함. **execute/fetch 호출 시점의 asyncio task contextvar를 읽는다**. pool worker의 init/reset callback에서는 request_id 없음 — 정상 동작. background pool maintenance task에서는 무관한 request_id가 보일 수 있음을 인지 (M4) |
| MCP `Context.request_context.request_id` | 사용 안 함. middleware가 항상 먼저 실행. audit.py는 contextvar만 읽음 |
| 단일 HTTP 요청에 MCP JSON-RPC batch (여러 call) | 모두 같은 request_id 사용. mcp_request_id 별도 필드 도입은 비범위 (L2) |
| Loki `| json` parse 실패 (구식 plain 라인 잔존) | parse 실패 라인은 `__error__` 라벨 부착. 쿼리 권장 패턴: `... | json | __error__="" | request_id="..."` (M5) |

## 9. 테스트

### 9.1 Unit
**`tests/test_logging_config.py` (신규)**
- `setup_logging()` 멱등성 (두 번 호출해도 핸들러 중복 없음)
- `logger.info("hi", extra={"k": "v"})` → stdout JSON에 `msg="hi"`, `k="v"`, `ts` 존재 (capture stdout via `capsys`)
- ts 포맷이 `^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$` 매치
- contextvar set 후 emit → `request_id` 키 포함
- contextvar unset 후 emit → **`request_id` 키 자체 부재** (None 출력 X, M6)
- `logger.exception(...)` → JSON 한 줄, `exc_info` 키에 traceback 문자열 (M7)

**`tests/test_request_id_middleware.py` (신규)**
- Starlette `TestClient` + 더미 endpoint:
  - 헤더 없음 → 응답에 `X-Request-Id` (32자 hex)
  - `X-Request-Id: abc-123` → 응답에 동일 값
  - `X-Request-Id: "\n` (invalid) → 응답에 새 UUID4 (요청 헤더와 다름)
  - 핸들러 내부에서 `get_request_id()` 호출 → 응답 헤더와 동일 값
  - **500 예외 핸들러에서도 응답 헤더 X-Request-Id 존재** (H3 회귀 방지)
  - 핸들러 종료 후 (별도 요청 사이클) contextvar 미설정 확인

**`tests/test_audit.py` 보강 (있다면)**
- contextvar set 상태에서 `record_event(...)` → DB row의 `request_id`가 contextvar 값과 일치
- contextvar unset에서는 uuid4 fallback (기존 동작 유지)

### 9.2 Integration smoke (`tests/test_logging_stack.py` 확장, M8)
- `test_request_id_cross_service_join`:
  1. 알려진 marker로 `MARK="REQ_PR_2A_$(date +%s)"`
  2. `curl -H "X-Request-Id: ${MARK}" http://localhost:18000/healthz`
  3. 응답 헤더 `X-Request-Id` == `${MARK}` 확인
  4. 10초 대기
  5. Loki query: `{project="mcp-server-howto",service="mcp-server"} | json | __error__="" | request_id="${MARK}"`
  6. 결과에 **access log 라인 (`logger="gunicorn.access"`) + 앱 라인 (`logger`가 `app.*` 또는 `uvicorn.error`)이 모두 ≥ 1건씩** 매칭

## 10. 롤백
- 모든 변경이 앱 코드 내부 — 1차 인프라(Loki/Alloy/Grafana)는 무영향.
- 롤백: 신규 파일 5개 삭제 + `app/main.py` `setup_logging`/middleware 라인 되돌리기 + `app/audit.py` 한 줄 되돌리기 + Dockerfile에서 `--logger-class` 제거 + `pyproject.toml`에서 `python-json-logger` 제거 후 `uv sync`.
- 데이터 손실 없음 (Loki 인덱스는 새 라인부터 JSON 키 인식, 기존 plain 라인은 그대로 보존).

## 11. 위험 (rev2 갱신)
| 위험 | 완화 |
|---|---|
| `formatTime` 오버라이드가 다른 logging consumer와 충돌 | root logger 하나만 핸들러를 reset; 다른 코드가 별도 Formatter 인스턴스 사용 시 영향 X |
| BaseHTTPMiddleware → pure ASGI 전환의 호환성 | ASGI scope/send/receive 표준 인터페이스만 사용. `RawContextMiddleware` 같은 외부 라이브러리 없음 → 의존 충돌 0 |
| FastMCP /mcp가 SSE/streaming 응답일 가능성 | send wrapper가 `http.response.start` 1회만 처리, body chunk는 그대로 forward → 스트리밍 정상 |
| gunicorn 26.x API 변경 (`access(self, resp, req, environ, request_time)`) | 검증된 시그니처 사용. 향후 메이저 업그레이드 시 회귀 테스트로 잡음 |
| Loki에 기존 plain 라인 + 신규 JSON 라인 혼재 | LogQL 쿼리 패턴에 `__error__=""` 추가 (M5). 점진 전환 가능 |
| 헤더 값이 매우 큰 경우 (보안) | 정규식이 64자 제한 → 더 길면 새로 생성, 원본 미보존 |
| backgound task (asyncio.create_task)가 stale request_id 보유 | 현재 코드 사용처 없음. 발견 시 task 시작 직후 `set_request_id(...)` 명시 규칙 (L3, 문서로 경고) |
| uvicorn.access 비활성으로 디버깅 채널 손실 | gunicorn JSON access가 동일 정보 + request_id까지 제공 → 손실 없음 |

## 12. 다음 이터레이션 후보 (별도 spec)
- **2B Loki request_id 추출 패널/쿼리 helper** — Grafana 대시보드에 `request_id` 검색 변수 추가, LogQL helper 함수 문서화
- **2C 알람 룰** — 5xx 급증, error rate spike, audit_events insert 실패 등
- **2D Tempo + OTel** — Starlette/asyncpg/redis auto-instrument, request_id ↔ trace_id 정렬
- gunicorn.error/master 로그까지 JSON으로 통일 (L1)
- mcp_request_id 별도 필드 수집 (L2)
- structlog 본격 도입 (deps 정리)
