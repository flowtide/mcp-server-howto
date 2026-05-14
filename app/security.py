"""
app/security.py
인증, 권한, 입력 검증, 출력 마스킹 구현.

로컬/개발 환경(MCP_AUTH_REQUIRED=false)에서는 mock actor를 반환해
인증 없이 tool을 테스트할 수 있다.
"""

import hashlib
import re

from mcp.server.fastmcp import Context

from app.errors import AuthorizationError
from app.settings import settings

# ── 권한 맵 ────────────────────────────────────────────────
# tool 이름 → 필요한 scope 집합
TOOL_PERMISSIONS: dict[str, set[str]] = {
    "lookup_customer": {"customer:read"},
    "search_customers": {"customer:read"},
    "get_customer_orders": {"customer:read"},
    "export_customer": {"customer:export"},
    "lookup_document": {"document:read"},
    "search_documents": {"document:read"},
    "update_document": {"document:write"},
    "delete_document": {"document:delete"},
}

# ── 출력 마스킹 패턴 ────────────────────────────────────────
_SENSITIVE_KEYS = frozenset({
    "password", "passwd", "secret", "token", "access_token",
    "refresh_token", "api_key", "ssn", "resident_id",
    "card_number", "cvv", "pin",
})

# 이메일 마스킹: abc@def.com → a**@def.com
_EMAIL_RE = re.compile(r"([^@\s]{1})([^@\s]*)(@[^\s]+)")

# 전화번호 마스킹: 010-1234-5678 → 010-****-5678
_PHONE_RE = re.compile(r"(\d{2,4}[-.\s]?)(\d{3,4})([-.\s]?\d{4})")


def get_actor_from_context(ctx: Context) -> dict:
    """
    컨텍스트에서 actor 정보를 추출한다.
    운영 환경에서는 JWT 검증 후 claim을 actor로 저장한다.
    개발 환경에서는 mock actor를 반환한다.
    """
    if not settings.auth_required:
        # 로컬 개발용 mock actor — 모든 scope 허용
        all_scopes = list({
            scope
            for scopes in TOOL_PERMISSIONS.values()
            for scope in scopes
        })
        return {
            "actor_id": "dev-user",
            "actor_id_hash": hash_value("dev-user"),
            "actor_type": "user",
            "scopes": all_scopes,
            "source_ip_hash": hash_value("127.0.0.1"),
        }

    # 실제 운영: ctx.request_context에서 검증된 actor 추출
    actor = getattr(ctx.request_context, "actor", None)
    if not actor:
        raise AuthorizationError("인증 정보가 없습니다.")
    return actor


def require_permission(ctx: Context, required_scope: str) -> None:
    """
    actor가 required_scope를 가지고 있는지 확인한다.
    없으면 AuthorizationError(PermissionError 계열)를 발생시킨다.
    """
    actor = get_actor_from_context(ctx)
    scopes = set(actor.get("scopes", []))
    if required_scope not in scopes:
        raise PermissionError(f"필요한 scope 없음: {required_scope}")


def hash_value(value: str) -> str:
    """
    개인식별값을 SHA-256 해시로 변환한다.
    감사 로그에는 원본 대신 이 값을 사용한다.
    """
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def mask_email(email: str) -> str:
    """이메일 앞부분을 마스킹한다: abc@def.com → a**@def.com"""
    return _EMAIL_RE.sub(lambda m: m.group(1) + "**" + m.group(3), email)


def mask_phone(phone: str) -> str:
    """전화번호 중간 부분을 마스킹한다: 010-1234-5678 → 010-****-5678"""
    return _PHONE_RE.sub(lambda m: m.group(1) + "****" + m.group(3), phone)


def redact_output(data: dict | list | str | None) -> dict | list | str | None:
    """
    tool 결과에서 민감 키를 재귀적으로 마스킹한다.
    """
    if isinstance(data, dict):
        return {
            k: "[REDACTED]" if k.lower() in _SENSITIVE_KEYS else redact_output(v)
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [redact_output(item) for item in data]
    return data


def validate_customer_id(customer_id: str) -> str:
    """
    customer_id 형식 검증: CUST- 로 시작하는 영숫자.
    """
    customer_id = customer_id.strip()
    if not re.match(r"^CUST-[A-Za-z0-9]{4,20}$", customer_id):
        from app.errors import ValidationError
        raise ValidationError(
            f"customer_id 형식 오류: 'CUST-XXXX' 형식이어야 합니다. 입력값: {customer_id!r}"
        )
    return customer_id


def validate_document_id(doc_id: str) -> str:
    """
    document_id 형식 검증: DOC- 로 시작하는 영숫자.
    """
    doc_id = doc_id.strip()
    if not re.match(r"^DOC-[A-Za-z0-9]{4,20}$", doc_id):
        from app.errors import ValidationError
        raise ValidationError(
            f"document_id 형식 오류: 'DOC-XXXX' 형식이어야 합니다. 입력값: {doc_id!r}"
        )
    return doc_id
