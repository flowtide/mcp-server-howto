# App Correlation Logging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Between PRs, run the clox Codex review checkpoint (or orchestrator-side independent verification).

**Goal:** 모든 앱 로그를 JSON 한 줄로 출력하고, 한 HTTP 요청에서 발생한 app/access/audit 로그를 `request_id`로 묶어 Loki에서 join 가능하게 한다.

**Architecture:** Pure ASGI middleware가 `X-Request-Id`를 sanitize/생성해 `contextvars.ContextVar`로 set + send wrapper로 응답 헤더 echo. `python-json-logger`의 `JsonFormatter` 서브클래스(`UtcMillisJsonFormatter`)가 ts(ms 정밀도 UTC)를 합성하고 None 필드를 제거. gunicorn 커스텀 `JsonAccessLogger`가 access log을 JSON으로 emit하면서 응답 헤더에서 request_id 추출.

**Tech Stack:** Python 3.12, Starlette, FastMCP, gunicorn 26.x, uvicorn, python-json-logger 3.x, asyncpg, redis, pytest.

**Spec:** `docs/specs/2026-05-16-app-correlation-logging-design.md` (rev2)

---

## File Structure

### New files
- `app/context.py` — `request_id_var: ContextVar`, getter/setter/clear 헬퍼
- `app/logging_config.py` — `UtcMillisJsonFormatter`, `RequestIdFilter`, `setup_logging()`
- `app/middleware/__init__.py` — 빈 패키지 마커
- `app/middleware/request_id.py` — `RequestIdASGIMiddleware` (pure ASGI)
- `app/gunicorn_logger.py` — `JsonAccessLogger` (gunicorn.glogging.Logger 서브클래스)
- `tests/test_logging_config.py` — formatter/filter/setup_logging 멱등성
- `tests/test_request_id_middleware.py` — middleware (정상/invalid 헤더/500 경로/contextvar 격리)
- `tests/test_audit_request_id.py` — contextvar↔audit row alignment

### Modified files
- `pyproject.toml` — `python-json-logger>=3.2,<4` 추가
- `Dockerfile` — `uv pip install` 목록에 동일 dep + CMD에 `--logger-class app.gunicorn_logger.JsonAccessLogger`
- `app/main.py` — `logging.basicConfig(...)` 삭제 → `setup_logging()`. `RequestIdASGIMiddleware` 등록
- `app/audit.py` — request_id 출처를 contextvar로. docstring `stdout(structlog)` → `stdout(python-json-logger JSON)`
- `tests/test_logging_stack.py` — `test_request_id_cross_service_join` 추가

---

## PR 분해 개요

| PR | 범위 | 검증 |
|---|---|---|
| **PR-1** | deps 추가 + `context.py` + `logging_config.py` + `main.py` setup_logging 교체 | unit 5개, Loki에서 JSON 라인 노출 (request_id는 아직 없음) |
| **PR-2** | `middleware/request_id.py` + `main.py` add_middleware | unit 5개(정상/invalid/500/contextvar 격리/응답헤더), Loki에서 app 라인에 request_id 노출 |
| **PR-3** | `audit.py` 리팩토 + unit | audit_events row.request_id == 로그 라인 request_id |
| **PR-4** | `gunicorn_logger.py` + Dockerfile CMD | gunicorn.access 라인이 JSON + request_id 포함 |
| **PR-5** | integration smoke 확장 + 모든 docs 커밋 | `test_request_id_cross_service_join` PASS |

---

## PR-1: deps + context + JSON logging

### Task 1.1: deps 추가 (pyproject + Dockerfile)

**Files:**
- Modify: `pyproject.toml`
- Modify: `Dockerfile`

- [ ] **Step 1: pyproject.toml dependencies에 추가**

`pyproject.toml`의 `dependencies` 목록 끝에 추가:
```toml
    "python-json-logger>=3.2,<4",
```
(주의: 기존 라인들과 동일한 들여쓰기 4 spaces.)

- [ ] **Step 2: Dockerfile의 `RUN uv pip install --system \` 블록에 같은 줄 추가**

기존 마지막 dep `"python-jose[cryptography]>=3.4.0"` 다음 줄에:
```dockerfile
    "python-json-logger>=3.2,<4"
```
(주의: 직전 줄에 trailing `\` 추가 필요 — 현재 마지막 줄에는 `\` 없음.)

- [ ] **Step 3: 로컬 환경에 설치**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv sync
```
Expected: `python-json-logger` 포함 패키지 다운로드. 0 종료.

- [ ] **Step 4: import 검증**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run python -c "from pythonjsonlogger.json import JsonFormatter; print(JsonFormatter)"
```
Expected: `<class 'pythonjsonlogger.json.JsonFormatter'>` 출력.

### Task 1.2: `app/context.py` 작성

**Files:**
- Create: `app/context.py`

- [ ] **Step 1: 파일 작성**

`app/context.py`:
```python
"""Per-request correlation ID propagated via ContextVar.

The middleware sets `request_id_var` on each HTTP request and any logger call
within the same asyncio task (including asyncpg/redis call sites) automatically
inherits the value via Python's contextvars.

Background asyncio tasks (`asyncio.create_task`) copy the context at creation
time — they may carry a stale request_id after the originating request ends.
For long-lived background work, call `set_request_id(...)` explicitly at task
start, or set to None to make logs request-less.
"""
from contextvars import ContextVar, Token

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def get_request_id() -> str | None:
    return request_id_var.get()


def set_request_id(value: str) -> Token:
    return request_id_var.set(value)


def clear_request_id(token: Token) -> None:
    request_id_var.reset(token)
```

- [ ] **Step 2: 가벼운 sanity 체크**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run python -c "from app.context import set_request_id, get_request_id, clear_request_id; t=set_request_id('abc'); assert get_request_id()=='abc'; clear_request_id(t); assert get_request_id() is None; print('ok')"
```
Expected: `ok` 출력.

### Task 1.3: `tests/test_logging_config.py` 작성 (failing first)

**Files:**
- Create: `tests/test_logging_config.py`

- [ ] **Step 1: 테스트 작성**

`tests/test_logging_config.py`:
```python
"""Unit tests for app.logging_config."""
import json
import logging
import re
from contextlib import contextmanager
from io import StringIO

import pytest


TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@contextmanager
def capture_root_stdout(monkeypatch):
    """Replace root handler stream with a StringIO and yield it."""
    import sys
    buf = StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    yield buf


def _parse_lines(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_setup_logging_emits_json_with_ts(monkeypatch):
    from app.logging_config import setup_logging
    setup_logging("INFO")
    # re-bind root handler stream after setup
    root = logging.getLogger()
    import sys
    root.handlers[0].stream = sys.stdout

    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf  # rebind to captured buffer
        logging.getLogger("t").info("hello", extra={"k": "v"})
    lines = _parse_lines(buf.getvalue())
    assert len(lines) == 1
    obj = lines[0]
    assert obj["msg"] == "hello"
    assert obj["level"] == "INFO"
    assert obj["logger"] == "t"
    assert obj["k"] == "v"
    assert TS_RE.match(obj["ts"]), f"bad ts: {obj['ts']!r}"


def test_setup_logging_idempotent():
    from app.logging_config import setup_logging
    setup_logging()
    setup_logging()
    setup_logging()
    root = logging.getLogger()
    assert len(root.handlers) == 1


def test_request_id_present_when_set(monkeypatch):
    from app.context import set_request_id, clear_request_id
    from app.logging_config import setup_logging
    setup_logging()
    root = logging.getLogger()
    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        token = set_request_id("req-test-1")
        try:
            logging.getLogger("t2").info("hi")
        finally:
            clear_request_id(token)
    obj = _parse_lines(buf.getvalue())[0]
    assert obj["request_id"] == "req-test-1"


def test_request_id_key_absent_when_unset(monkeypatch):
    from app.logging_config import setup_logging
    setup_logging()
    root = logging.getLogger()
    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        logging.getLogger("t3").info("hi")
    obj = _parse_lines(buf.getvalue())[0]
    assert "request_id" not in obj, f"unexpected request_id field: {obj}"


def test_logger_exception_keeps_single_line(monkeypatch):
    from app.logging_config import setup_logging
    setup_logging()
    root = logging.getLogger()
    with capture_root_stdout(monkeypatch) as buf:
        root.handlers[0].stream = buf
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            logging.getLogger("t4").exception("caught")
    # Even with multiline traceback, output is one JSON object per call.
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    assert len(lines) == 1
    obj = json.loads(lines[0])
    assert obj["msg"] == "caught"
    assert "exc_info" in obj
    assert "RuntimeError" in obj["exc_info"]
    assert "boom" in obj["exc_info"]
```

- [ ] **Step 2: 테스트 실행 — FAIL 확인 (모듈 없음)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_config.py -v
```
Expected: ImportError 또는 ModuleNotFoundError로 5개 ERROR.

### Task 1.4: `app/logging_config.py` 구현

**Files:**
- Create: `app/logging_config.py`

- [ ] **Step 1: 파일 작성**

`app/logging_config.py`:
```python
"""Root logger setup using python-json-logger with UTC ms timestamps.

- `UtcMillisJsonFormatter`: overrides formatTime() to produce
  `YYYY-MM-DDTHH:MM:SS.mmmZ`, and process_log_record() to strip None values
  (notably request_id when the ContextVar is unset).
- `RequestIdFilter`: attaches the current request_id_var value to each record.
- `setup_logging()`: idempotent. Resets root handlers, attaches a single
  StreamHandler(stdout) with the formatter+filter, and silences
  `uvicorn.access` so the custom gunicorn JSON access logger has the sole
  HTTP-access channel.

CAVEAT: ContextVar values are NOT automatically copied by
`loop.run_in_executor()` (separate threads). The app does not currently use it.
"""
import logging
import sys
from datetime import datetime, timezone

from pythonjsonlogger.json import JsonFormatter

from app.context import get_request_id


class UtcMillisJsonFormatter(JsonFormatter):
    def formatTime(self, record, datefmt=None):  # type: ignore[override]
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(record.msecs):03d}Z"

    def process_log_record(self, log_record):  # type: ignore[override]
        log_record.pop("msecs", None)
        return {k: v for k, v in log_record.items() if v is not None}


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()  # may be None — formatter strips
        return True


def setup_logging(level: str = "INFO") -> None:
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

    # Suppress uvicorn.access — gunicorn JsonAccessLogger owns HTTP access lines.
    uv_access = logging.getLogger("uvicorn.access")
    uv_access.handlers = []
    uv_access.propagate = False
    uv_access.disabled = True

    # Let uvicorn.error and gunicorn.error propagate to root (become JSON).
    for name in ("uvicorn.error", "gunicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
```

- [ ] **Step 2: 테스트 PASS 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_config.py -v
```
Expected: 5 PASSED.

### Task 1.5: `app/main.py`에서 `setup_logging()` 호출로 교체

**Files:**
- Modify: `app/main.py:26-...` (`logging.basicConfig(...)` 블록 전체 제거)

- [ ] **Step 1: 현재 basicConfig 블록 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && grep -n -A4 'logging.basicConfig' app/main.py
```
- [ ] **Step 2: 교체**

`app/main.py`에서 `import logging` 직후의 `logging.basicConfig(...)` 호출 블록을 삭제하고, 그 자리에 다음을 삽입:
```python
from app.logging_config import setup_logging

setup_logging()
```
(다른 import 그룹과의 위치 조정은 ruff/isort에 맡김. `import logging` 라인 자체는 유지 — `logging.getLogger(...)` 다른 곳에서 사용.)

- [ ] **Step 3: 컨테이너 빌드 후 JSON 출력 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose build mcp-server && docker compose up -d --force-recreate mcp-server
sleep 15
docker compose logs mcp-server --tail 10
```
Expected: 각 로그 라인이 JSON 객체. 예: `{"ts":"...","level":"INFO","logger":"app.main","msg":"..."}`. plain text 라인 없음 (uvicorn.access 비활성 확인).

- [ ] **Step 4: Loki에 도달 확인**

Run:
```bash
docker compose exec -T loki wget -qO- 'http://localhost:3100/loki/api/v1/labels' | python3 -m json.tool
```
Expected: 라벨 변화 없음 (여전히 `instance/project/service` 3개). JSON 본문 처리는 클라이언트 쿼리 시점.

- [ ] **Step 5: 헬스체크 통과 확인 (회귀 방지)**

Run:
```bash
sleep 10 && docker compose ps --format '{{.Service}} {{.Status}}' | grep mcp-server
```
Expected: `mcp-server Up X seconds (healthy)`.

### Task 1.6: PR-1 커밋

- [ ] **Step 1: 변경 파일 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && git status --short
```

- [ ] **Step 2: stage + 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add pyproject.toml uv.lock Dockerfile app/context.py app/logging_config.py app/main.py tests/test_logging_config.py && \
  git commit -m "feat(logging): JSON structured logging via python-json-logger (PR-1/2A)

- app/context.py: request_id_var ContextVar + helpers
- app/logging_config.py: UtcMillisJsonFormatter (ms UTC ts, None-strip),
  RequestIdFilter, idempotent setup_logging() with uvicorn.access disabled
- app/main.py: replace logging.basicConfig with setup_logging()
- Dockerfile / pyproject.toml: + python-json-logger>=3.2,<4
- tests/test_logging_config.py: 5 unit tests (ts format, idempotency,
  request_id present/absent, exception single-line)"
```

---

## PR-2: pure ASGI request_id middleware

### Task 2.1: `tests/test_request_id_middleware.py` 작성 (failing first)

**Files:**
- Create: `tests/test_request_id_middleware.py`

- [ ] **Step 1: 테스트 작성**

`tests/test_request_id_middleware.py`:
```python
"""Unit tests for app.middleware.request_id.RequestIdASGIMiddleware."""
import re
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient


UUID_HEX_RE = re.compile(r"^[0-9a-f]{32}$")


def _build_app():
    from app.context import get_request_id
    from app.middleware.request_id import RequestIdASGIMiddleware

    async def show(request: Request) -> Response:
        return JSONResponse({"rid_in_handler": get_request_id()})

    async def boom(request: Request) -> Response:
        raise RuntimeError("intentional 500")

    app = Starlette(
        routes=[Route("/show", show), Route("/boom", boom)],
        debug=False,
    )
    app.add_middleware(RequestIdASGIMiddleware)
    return app


def test_response_has_request_id_when_missing():
    client = TestClient(_build_app())
    r = client.get("/show")
    rid = r.headers["X-Request-Id"]
    assert UUID_HEX_RE.match(rid), f"unexpected rid: {rid!r}"
    assert r.json()["rid_in_handler"] == rid


def test_response_echoes_valid_inbound_header():
    client = TestClient(_build_app())
    r = client.get("/show", headers={"X-Request-Id": "abc-123_X"})
    assert r.headers["X-Request-Id"] == "abc-123_X"
    assert r.json()["rid_in_handler"] == "abc-123_X"


def test_malformed_header_is_regenerated():
    client = TestClient(_build_app())
    r = client.get("/show", headers={"X-Request-Id": "bad value with space"})
    rid = r.headers["X-Request-Id"]
    assert UUID_HEX_RE.match(rid)
    assert rid != "bad value with space"


def test_request_id_header_present_on_500():
    client = TestClient(_build_app(), raise_server_exceptions=False)
    r = client.get("/boom", headers={"X-Request-Id": "trace-500-1"})
    assert r.status_code == 500
    assert r.headers["X-Request-Id"] == "trace-500-1"


def test_contextvar_cleared_between_requests():
    from app.context import get_request_id
    client = TestClient(_build_app())
    r1 = client.get("/show", headers={"X-Request-Id": "first-1"})
    assert r1.json()["rid_in_handler"] == "first-1"
    assert get_request_id() is None  # outside any request now
    r2 = client.get("/show", headers={"X-Request-Id": "second-2"})
    assert r2.json()["rid_in_handler"] == "second-2"
    assert get_request_id() is None
```

- [ ] **Step 2: 테스트 실행 — FAIL 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_request_id_middleware.py -v
```
Expected: ImportError (`app.middleware.request_id` 없음) 또는 ModuleNotFoundError.

### Task 2.2: middleware 패키지 + 구현

**Files:**
- Create: `app/middleware/__init__.py`
- Create: `app/middleware/request_id.py`

- [ ] **Step 1: 패키지 마커**

Run:
```bash
mkdir -p /home/gnew/src/mcp-server-howto/app/middleware && \
  : > /home/gnew/src/mcp-server-howto/app/middleware/__init__.py
```

- [ ] **Step 2: middleware 작성**

`app/middleware/request_id.py`:
```python
"""Pure ASGI middleware that injects an X-Request-Id correlation header.

Why pure ASGI (not BaseHTTPMiddleware):
- BaseHTTPMiddleware has documented contextvars limitations (cannot propagate
  upward across the call boundary in some configurations).
- BaseHTTPMiddleware re-buffers streaming responses.
- We need to mutate `http.response.start.headers` *before* the response is
  flushed AND before resetting the ContextVar — pure ASGI gives precise
  control via a send wrapper.

Inbound `X-Request-Id` is accepted only if it matches `^[A-Za-z0-9_-]{1,64}$`
to prevent log injection. Otherwise a fresh `uuid4().hex` is generated.
"""
import re
import uuid
from collections.abc import Awaitable, Callable, MutableMapping

from app.context import request_id_var

HEADER_BYTES = b"x-request-id"
PATTERN = re.compile(rb"^[A-Za-z0-9_-]{1,64}$")

Scope = MutableMapping
Message = MutableMapping
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class RequestIdASGIMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw = b""
        for name, value in scope.get("headers", []) or []:
            if name == HEADER_BYTES:
                raw = value
                break
        rid_bytes = raw if PATTERN.fullmatch(raw) else uuid.uuid4().hex.encode("ascii")
        rid = rid_bytes.decode("ascii")

        token = request_id_var.set(rid)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers = [
                    (k, v) for (k, v) in headers if k.lower() != HEADER_BYTES
                ]
                headers.append((HEADER_BYTES, rid_bytes))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            request_id_var.reset(token)
```

- [ ] **Step 3: 테스트 PASS 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_request_id_middleware.py -v
```
Expected: 5 PASSED.

### Task 2.3: `app/main.py`에 middleware 등록

**Files:**
- Modify: `app/main.py:96+` (Starlette 생성 직후 `add_middleware`)

- [ ] **Step 1: 등록**

`app/main.py`에서 `app = Starlette(...)` 다음 줄에 추가:
```python
from app.middleware.request_id import RequestIdASGIMiddleware

app.add_middleware(RequestIdASGIMiddleware)
```
(import는 파일 상단으로 옮겨도 무방.)

- [ ] **Step 2: 컨테이너 재기동**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose build mcp-server && docker compose up -d --force-recreate mcp-server
sleep 15
```

- [ ] **Step 3: 응답 헤더 echo + 로그 라인 request_id 확인**

Run:
```bash
curl -sI -H "X-Request-Id: test-pr2-rid" http://localhost:18000/healthz | grep -i x-request-id
sleep 5
docker compose logs mcp-server --since 10s 2>&1 | grep -o 'test-pr2-rid' | head -3
```
Expected:
- 첫 줄: `X-Request-Id: test-pr2-rid` 또는 `x-request-id: test-pr2-rid`
- 둘째 출력: 최소 1건 `test-pr2-rid` 매칭 (app 로그 라인)

- [ ] **Step 4: Loki LogQL 쿼리로 확인**

Run:
```bash
END_NS=$(date +%s%N); START_NS=$((END_NS - 300000000000))
docker compose exec -T loki wget -qO- \
  "http://localhost:3100/loki/api/v1/query_range?query=%7Bproject%3D%22mcp-server-howto%22%2Cservice%3D%22mcp-server%22%7D%20%7C%20json%20%7C%20__error__%3D%22%22%20%7C%20request_id%3D%22test-pr2-rid%22&start=$START_NS&end=$END_NS" \
  | python3 -m json.tool | head -30
```
Expected: `data.result`에 최소 1개 stream + `request_id=test-pr2-rid` 라벨 매칭 라인.

### Task 2.4: PR-2 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add app/middleware/__init__.py app/middleware/request_id.py app/main.py tests/test_request_id_middleware.py && \
  git commit -m "feat(logging): pure ASGI X-Request-Id middleware (PR-2/2A)

- app/middleware/request_id.py: RequestIdASGIMiddleware
  * pure ASGI (avoids BaseHTTPMiddleware contextvar limitation)
  * send wrapper injects response header at http.response.start,
    BEFORE contextvar reset — keeps header on 500 paths
  * inbound X-Request-Id sanitized via ^[A-Za-z0-9_-]{1,64}$, else uuid4().hex
- app/main.py: app.add_middleware(RequestIdASGIMiddleware)
- tests/test_request_id_middleware.py: 5 tests (missing/valid/malformed/
  500-path/cross-request isolation)"
```

---

## PR-3: audit.py refactor (contextvar 정렬)

### Task 3.1: `tests/test_audit_request_id.py` 작성 (failing first)

**Files:**
- Create: `tests/test_audit_request_id.py`

- [ ] **Step 1: 테스트 작성**

`tests/test_audit_request_id.py`:
```python
"""Unit tests: audit.record_event picks request_id from ContextVar."""
import uuid
import pytest

from app.context import set_request_id, clear_request_id


@pytest.mark.asyncio
async def test_audit_uses_contextvar_when_set(monkeypatch):
    """When request_id_var is set, audit.record_event passes the same id."""
    from app import audit

    captured: dict = {}

    async def fake_write(event_row, prev_hash):
        captured["request_id"] = event_row["request_id"]
        return "stub-hash"

    monkeypatch.setattr(audit, "_persist_event", fake_write, raising=False)
    # Force local-only path (no DB) so we hit the contextvar lookup line.
    monkeypatch.setattr(audit.settings, "audit_db_dsn", None, raising=False)

    token = set_request_id("ctxvar-rid-1")
    try:
        await audit.record_event(
            ctx=None,
            action="test.action",
            actor="tester",
            metadata=None,
        )
    finally:
        clear_request_id(token)

    assert captured.get("request_id") == "ctxvar-rid-1"


@pytest.mark.asyncio
async def test_audit_falls_back_to_uuid_when_unset(monkeypatch):
    """When contextvar is unset, a fresh uuid4 is used."""
    from app import audit

    captured: dict = {}

    async def fake_write(event_row, prev_hash):
        captured["request_id"] = event_row["request_id"]
        return "stub-hash"

    monkeypatch.setattr(audit, "_persist_event", fake_write, raising=False)
    monkeypatch.setattr(audit.settings, "audit_db_dsn", None, raising=False)

    await audit.record_event(
        ctx=None,
        action="test.action",
        actor="tester",
        metadata=None,
    )
    # Should be a UUID4 hex/str — not None
    rid = captured.get("request_id")
    assert rid is not None
    uuid.UUID(str(rid))  # raises ValueError if not a valid UUID
```

NOTE: 이 테스트는 audit.py의 내부 구조에 의존합니다. 다음 Step에서 audit.py를 수정할 때 `_persist_event` 헬퍼가 없으면 그냥 `record_event` 함수 안에서 사용하는 실제 write 호출(asyncpg connection)을 monkeypatch해야 합니다. 실제 audit.py 구조를 보고 적절한 monkeypatch target을 골라야 함 — 실패 시 step 1.3에서 적합한 path로 변경.

- [ ] **Step 2: 테스트 실행 — FAIL 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_audit_request_id.py -v
```
Expected: FAIL — `audit.record_event`가 아직 contextvar를 안 보고 있거나 `_persist_event` 헬퍼가 없음.

### Task 3.2: `app/audit.py` 수정

**Files:**
- Modify: `app/audit.py:135` (request_id 계산 한 줄)
- Modify: `app/audit.py:1-10` (docstring 정정)

- [ ] **Step 1: 현재 line 135 확인**

Run:
```bash
sed -n '130,142p' /home/gnew/src/mcp-server-howto/app/audit.py
```

- [ ] **Step 2: import 추가 (파일 상단)**

`app/audit.py`의 `from app.settings import settings` 다음 줄에 추가:
```python
from app.context import get_request_id
```

- [ ] **Step 3: line 135 교체**

`app/audit.py:135` (기존):
```python
    request_id = str(getattr(getattr(ctx, "request_context", None), "request_id", uuid.uuid4()))
```
→ 다음으로 교체:
```python
    request_id = get_request_id() or str(uuid.uuid4())
```

- [ ] **Step 4: docstring 정정 (파일 상단)**

`app/audit.py` 모듈 docstring에서 `stdout(structlog)`을 `stdout(python-json-logger JSON)`으로 교체.

- [ ] **Step 5: 테스트 PASS 확인 (monkeypatch target 조정 필요시 같이)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_audit_request_id.py -v
```
Expected: 2 PASSED. 실패 시 audit.py 내부 write 호출 라인을 보고 monkeypatch target을 정확히 (예: `audit._pool.acquire` 또는 `audit.asyncpg.connect`) 잡아 테스트 재작성.

- [ ] **Step 6: 기존 audit 테스트(있다면) 회귀 없는지 확인**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/ -v -k audit
```
Expected: 모두 PASSED (test_audit_request_id의 2개 + 기존 audit 테스트가 있다면 그들도).

### Task 3.3: PR-3 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add app/audit.py tests/test_audit_request_id.py && \
  git commit -m "refactor(audit): read request_id from ContextVar instead of MCP Context (PR-3/2A)

- app/audit.py: request_id = get_request_id() or uuid4()
  * single source of truth — middleware-set ContextVar
  * audit_events row request_id now matches log line request_id
- docstring fix: stdout(structlog) -> stdout(python-json-logger JSON)
- tests/test_audit_request_id.py: 2 tests for set / unset paths"
```

---

## PR-4: gunicorn JsonAccessLogger

### Task 4.1: `app/gunicorn_logger.py` 작성

**Files:**
- Create: `app/gunicorn_logger.py`

- [ ] **Step 1: 파일 작성**

`app/gunicorn_logger.py`:
```python
"""Gunicorn custom access logger that emits JSON lines with request_id.

The default access logger uses a plain Apache-style format. We want the same
JSON shape as the app logger so Loki can `| json` and filter both streams
uniformly. We pull `request_id` from the *response* X-Request-Id header
(set by RequestIdASGIMiddleware) — falling back to the inbound header.

Does NOT call super().access() to avoid double emission with the gunicorn
default formatter.
"""
import json
import logging
import sys
from datetime import datetime, timezone

from gunicorn import glogging


def _utc_iso_ms() -> str:
    d = datetime.now(tz=timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def _extract_request_id(resp, environ) -> str | None:
    headers = getattr(resp, "headers", None)
    if headers:
        for k, v in headers:
            if isinstance(k, bytes):
                k = k.decode("latin-1")
            if k.lower() == "x-request-id":
                if isinstance(v, bytes):
                    v = v.decode("latin-1")
                return v
    return environ.get("HTTP_X_REQUEST_ID")


class JsonAccessLogger(glogging.Logger):
    def setup(self, cfg):
        super().setup(cfg)
        for h in list(self.access_log.handlers):
            self.access_log.removeHandler(h)
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.access_log.addHandler(handler)
        self.access_log.propagate = False
        self.access_log.setLevel(logging.INFO)

    def access(self, resp, req, environ, request_time):
        try:
            status = int(str(getattr(resp, "status", "0")).split()[0])
        except (TypeError, ValueError):
            status = getattr(resp, "status_code", 0) or 0

        payload = {
            "ts": _utc_iso_ms(),
            "level": "INFO",
            "logger": "gunicorn.access",
            "method": req.method,
            "path": environ.get("RAW_URI", req.path),
            "status": status,
            "duration_ms": int(request_time.total_seconds() * 1000),
            "bytes": getattr(resp, "sent", 0),
        }
        rid = _extract_request_id(resp, environ)
        if rid:
            payload["request_id"] = rid

        self.access_log.info(json.dumps(payload, default=str))
```

### Task 4.2: Dockerfile CMD 갱신

**Files:**
- Modify: `Dockerfile` (CMD 배열의 마지막에 `--logger-class` 추가)

- [ ] **Step 1: 현재 CMD 확인**

Run:
```bash
sed -n '36,45p' /home/gnew/src/mcp-server-howto/Dockerfile
```

- [ ] **Step 2: `--error-logfile -` 다음에 두 줄 추가**

기존 `"--error-logfile", "-"` (CMD 배열의 마지막 항목) 다음에 콤마 + 다음 추가:
```dockerfile
     "--logger-class", "app.gunicorn_logger.JsonAccessLogger"]
```
(주의: 기존 마지막 `"-"]`의 닫는 대괄호를 떼고 `"-",` + 새 라인 + `"--logger-class", "app.gunicorn_logger.JsonAccessLogger"]`로.)

최종 CMD 예시:
```dockerfile
CMD ["gunicorn", "app.main:app", \
     "-k", "uvicorn.workers.UvicornWorker", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "1", \
     "--timeout", "60", \
     "--graceful-timeout", "30", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "--logger-class", "app.gunicorn_logger.JsonAccessLogger"]
```

- [ ] **Step 3: rebuild + restart**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && docker compose build mcp-server && docker compose up -d --force-recreate mcp-server
sleep 15
```

- [ ] **Step 4: access log JSON + request_id 확인**

Run:
```bash
curl -sI -H "X-Request-Id: pr4-access-rid" http://localhost:18000/healthz > /dev/null
sleep 5
docker compose logs mcp-server --since 10s 2>&1 | grep gunicorn.access | tail -3
```
Expected: `{"ts":"...","level":"INFO","logger":"gunicorn.access","method":"GET","path":"/healthz","status":200,...,"request_id":"pr4-access-rid"}` 형태 JSON 라인.

- [ ] **Step 5: 중복 access log 없음 확인 (uvicorn.access 비활성 + super().access() 미호출)**

Run:
```bash
curl -s -H "X-Request-Id: pr4-dup-check" http://localhost:18000/healthz > /dev/null
sleep 5
docker compose logs mcp-server --since 10s 2>&1 | grep -c 'pr4-dup-check'
```
Expected: 정수 출력. /healthz는 app 내부 로그가 거의 없으므로 access log 1줄(±)만 매칭 — `4` 이하면 정상. (대량 중복 매칭이면 super().access() 호출됐는지 의심)

### Task 4.3: PR-4 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add app/gunicorn_logger.py Dockerfile && \
  git commit -m "feat(logging): gunicorn JSON access logger with request_id (PR-4/2A)

- app/gunicorn_logger.py: JsonAccessLogger
  * pulls X-Request-Id from response headers (set by middleware), inbound fallback
  * does NOT call super().access() (avoids double-emit with default formatter)
  * setup() resets access_log handlers + propagate=False
- Dockerfile: gunicorn --logger-class app.gunicorn_logger.JsonAccessLogger"
```

---

## PR-5: integration smoke + final docs commit

### Task 5.1: smoke test 확장

**Files:**
- Modify: `tests/test_logging_stack.py` (test 함수 추가)

- [ ] **Step 1: 기존 파일 끝에 함수 추가**

`tests/test_logging_stack.py` 끝에 추가:
```python


def test_request_id_cross_service_join():
    """Marker request_id appears in BOTH app log and gunicorn.access log."""
    import time as _time
    marker = f"REQ_2A_{int(_time.time())}"

    # Hit /healthz with the marker
    r = httpx.get(
        "http://localhost:18000/healthz",
        headers={"X-Request-Id": marker},
        timeout=5,
    )
    assert r.status_code == 200
    assert r.headers.get("X-Request-Id") == marker

    _time.sleep(10)  # let Alloy push to Loki

    end_ns = _time.time_ns()
    start_ns = end_ns - 5 * 60 * 1_000_000_000

    resp = httpx.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
        params={
            "query": (
                f'{{project="mcp-server-howto",service="mcp-server"}} '
                f'| json | __error__="" | request_id="{marker}"'
            ),
            "start": str(start_ns),
            "end": str(end_ns),
        },
        auth=GRAFANA_AUTH,
        timeout=10,
    )
    assert resp.status_code == 200, resp.text
    streams = resp.json()["data"]["result"]
    loggers_seen = set()
    for stream in streams:
        for _ts, line in stream["values"]:
            try:
                obj = __import__("json").loads(line)
            except Exception:
                continue
            if obj.get("request_id") == marker:
                loggers_seen.add(obj.get("logger", ""))
    assert "gunicorn.access" in loggers_seen, (
        f"gunicorn.access missing. saw: {loggers_seen}"
    )
    # any app.* logger or uvicorn.error counts as "app side"
    app_seen = any(
        lg.startswith("app.") or lg == "uvicorn.error" or lg == "root"
        for lg in loggers_seen
    )
    assert app_seen, f"no app-side log line matched. saw: {loggers_seen}"
```

- [ ] **Step 2: 실행 (스택 가동 중)**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && uv run pytest tests/test_logging_stack.py -v
```
Expected: 5 PASSED (기존 4 + 신규 1).

### Task 5.2: 모든 docs 함께 커밋

- [ ] **Step 1: 커밋**

Run:
```bash
cd /home/gnew/src/mcp-server-howto && \
  git add tests/test_logging_stack.py docs/specs docs/plans && \
  git commit -m "test(logging): cross-service request_id join smoke (PR-5/2A)

- tests/test_logging_stack.py: test_request_id_cross_service_join
  verifies same marker appears in gunicorn.access + app-side logs in Loki
- docs/specs/2026-05-16-app-correlation-logging-design.md: rev2 spec
- docs/plans/2026-05-16-app-correlation-logging.md: implementation plan"
```

---

## Self-Review (writing-plans 스킬 요구)

### Spec coverage 점검
- §0 변경 사유 (Promtail→Alloy, 등) → PR 흐름 전체에 반영 ✓
- §2 결정 사항 표 → 각 PR 코드/주석에 반영 (Pure ASGI: PR-2, send wrapper: PR-2, formatTime override: PR-1, super().access() 미호출: PR-4, uvicorn.access disable: PR-1, ts format: PR-1) ✓
- §4 컴포넌트 — context.py(1.2), logging_config.py(1.4), middleware(2.2), gunicorn_logger(4.1), main.py(1.5+2.3), audit.py(3.2), Dockerfile/pyproject(1.1+4.2) ✓
- §5.x 인터페이스 — 모두 코드로 명시 ✓
- §6 데이터 흐름 — 검증은 PR-2 step 3-4 + PR-5 smoke ✓
- §7 스키마 — 테스트(1.3, 4.x)에서 키/형식 검증 ✓
- §8 엣지케이스 — 500 path test(2.1), invalid header(2.1), contextvar isolation(2.1) ✓
- §9 테스트 — 1.3, 2.1, 3.1, 5.1 ✓
- §10 롤백 — spec에 기록 (plan에는 별도 task 불필요) ✓
- §11 위험 — 각 코드에 주석으로 반영 ✓

### Placeholder 검색
- "TBD", "TODO", "fill in" — 없음
- 코드 블록 완전성 — 확인 (Task 3.1의 monkeypatch target은 audit.py 내부 구조 보고 조정 명시 — 의도적 유연성)

### Type/명명 일관성
- 헤더 정규식: `^[A-Za-z0-9_-]{1,64}$` (spec/middleware/middleware test 모두 동일)
- HEADER_BYTES = `b"x-request-id"` (middleware)
- request_id_var (context.py) — middleware/logging_config/audit 모두 같은 import
- `gunicorn.access` logger name — gunicorn_logger.py(default 상속) + smoke test 모두 동일
- `JsonAccessLogger` 클래스명 — gunicorn_logger.py + Dockerfile `--logger-class` 모두 동일
- `UtcMillisJsonFormatter` 클래스명 — logging_config.py 내부만 사용

문제 없음.
