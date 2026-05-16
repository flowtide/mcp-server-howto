"""
app/audit.py
감사 이벤트 기록 모듈.

- HMAC SHA-256 hash chain으로 이벤트 무결성을 보호한다.
- 로컬 개발 환경에서는 stdout(python-json-logger JSON)에만 출력하고 DB insert를 건너뛴다.
- 운영 환경에서는 asyncpg로 PostgreSQL audit_events 테이블에 append-only insert한다.
"""

import hashlib
import hmac
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from app.context import get_request_id
from app.metrics import MCP_AUDIT_EVENTS, MCP_AUDIT_WRITE_ERRORS
from app.settings import settings

logger = logging.getLogger(__name__)

# 프로세스 내 마지막 이벤트 hash (단일 워커 기준; 멀티워커는 DB에서 조회)
_last_event_hash: str | None = None


# ── 직렬화 ──────────────────────────────────────────────────

def canonical_json(data: dict[str, Any]) -> bytes:
    """결정론적 JSON 직렬화 (sort_keys=True)."""
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


# ── Hash chain ─────────────────────────────────────────────

def compute_event_hash(event: dict[str, Any], prev_hash: str | None) -> str:
    """HMAC-SHA256으로 이벤트 hash를 계산한다."""
    payload = {**event, "prev_hash": prev_hash}
    return hmac.new(
        settings.audit_hmac_secret.encode("utf-8"),
        canonical_json(payload),
        hashlib.sha256,
    ).hexdigest()


# ── Metadata sanitize ──────────────────────────────────────

def safe_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """민감 키를 [REDACTED]로 대체한다."""
    if not metadata:
        return {}
    blocked = {"password", "token", "access_token", "refresh_token", "secret", "api_key"}
    return {
        k: "[REDACTED]" if k.lower() in blocked else v
        for k, v in metadata.items()
    }


# ── DB insert (asyncpg) ────────────────────────────────────

async def _insert_audit_event(event_row: dict[str, Any]) -> None:
    """
    asyncpg를 사용해 audit_events 테이블에 insert한다.
    DB를 사용할 수 없는 경우 MCP_AUDIT_WRITE_ERRORS를 증가시키고
    로그에 기록한 뒤 예외를 전파한다.
    """
    try:
        import asyncpg  # 런타임 import: DB 없는 로컬 환경에서도 서버 기동 가능
        conn = await asyncpg.connect(settings.audit_db_dsn, timeout=5)
        try:
            await conn.execute(
                """
                INSERT INTO audit_events (
                    event_id, occurred_at, request_id,
                    actor_id_hash, actor_type, source_ip_hash,
                    action, resource_type, resource_id_hash, tool_name,
                    outcome, reason, metadata, prev_hash, event_hash
                ) VALUES (
                    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15
                )
                """,
                event_row["event_id"],
                event_row["occurred_at"],
                event_row["request_id"],
                event_row["actor_id_hash"],
                event_row["actor_type"],
                event_row["source_ip_hash"],
                event_row["action"],
                event_row["resource_type"],
                event_row["resource_id_hash"],
                event_row["tool_name"],
                event_row["outcome"],
                event_row["reason"],
                json.dumps(event_row["metadata"], ensure_ascii=False, default=str),
                event_row["prev_hash"],
                event_row["event_hash"],
            )
        finally:
            await conn.close()
    except Exception as exc:
        MCP_AUDIT_WRITE_ERRORS.inc()
        logger.error("audit_db_insert_failed", exc_info=exc, event_id=event_row.get("event_id"))
        raise


# ── 공개 API ───────────────────────────────────────────────

async def record_audit_event(
    *,
    ctx,
    action: str,
    outcome: str,
    resource_type: str | None = None,
    resource_id_hash: str | None = None,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """
    감사 이벤트를 기록한다.
    - audit_enabled=false: 즉시 반환
    - 로컬 환경(audit_db_dsn 미설정): 로그에만 출력
    - 운영 환경: PostgreSQL insert
    """
    global _last_event_hash

    if not settings.audit_enabled:
        return

    request_id = get_request_id() or str(uuid.uuid4())
    actor: dict = getattr(getattr(ctx, "request_context", None), "actor", {}) or {}

    event: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "occurred_at": datetime.now(UTC).isoformat(),
        "request_id": request_id,
        "actor_id_hash": actor.get("actor_id_hash"),
        "actor_type": actor.get("actor_type", "unknown"),
        "source_ip_hash": actor.get("source_ip_hash"),
        "action": action,
        "resource_type": resource_type,
        "resource_id_hash": resource_id_hash,
        "tool_name": (metadata or {}).get("tool"),
        "outcome": outcome,
        "reason": reason,
        "metadata": safe_metadata(metadata),
    }

    prev_hash = _last_event_hash
    event_hash = compute_event_hash(event, prev_hash)
    _last_event_hash = event_hash

    event_row = {**event, "prev_hash": prev_hash, "event_hash": event_hash}

    # Prometheus 보조 카운터
    MCP_AUDIT_EVENTS.labels(action=action, outcome=outcome).inc()

    # 로컬 개발: 콘솔 출력만
    is_local = settings.environment == "local"
    if is_local:
        logger.info("AUDIT_EVENT (local) %s", json.dumps(event_row, ensure_ascii=False, default=str))
        return

    # 운영: DB insert
    await _insert_audit_event(event_row)
