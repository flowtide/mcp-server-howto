"""
app/tools/document.py
문서 도메인 예시 데이터 및 조회/수정 로직.

실제 운영에서는 Elasticsearch, S3, DB 등을 사용한다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

# ── 예시 데이터 ────────────────────────────────────────────
DOCUMENT_DB: dict[str, dict[str, Any]] = {
    "DOC-0001": {
        "document_id": "DOC-0001",
        "title": "MCP 서버 아키텍처 설계서",
        "category": "architecture",
        "author": "hillkim",
        "created_at": "2026-01-10T09:00:00Z",
        "updated_at": "2026-05-01T14:30:00Z",
        "version": 3,
        "status": "published",
        "tags": ["MCP", "FastMCP", "Python", "아키텍처"],
        "summary": "Python FastMCP 기반 MCP 서버의 전체 아키텍처 및 컴포넌트 설계를 기술한 문서.",
        "content": (
            "# MCP 서버 아키텍처\n\n"
            "## 1. 개요\nFastMCP를 사용한 Streamable HTTP 기반 MCP 서버 구현.\n\n"
            "## 2. 컴포넌트\n- ASGI App (Starlette)\n- FastMCP Server\n- PostgreSQL Audit Store\n- Prometheus + Grafana\n"
        ),
        "word_count": 1240,
        "access_level": "internal",
    },
    "DOC-0002": {
        "document_id": "DOC-0002",
        "title": "API 게이트웨이 연동 가이드",
        "category": "guide",
        "author": "devteam",
        "created_at": "2026-02-20T11:00:00Z",
        "updated_at": "2026-04-15T09:00:00Z",
        "version": 1,
        "status": "draft",
        "tags": ["API Gateway", "인증", "JWT"],
        "summary": "MCP 서버 앞단에 API 게이트웨이를 구성하고 JWT 인증을 적용하는 방법.",
        "content": (
            "# API 게이트웨이 연동\n\n"
            "## 1. JWT 검증\nIssuer, Audience, 서명 알고리즘을 확인한다.\n\n"
            "## 2. Rate Limiting\n초당 100 요청 이하로 제한.\n"
        ),
        "word_count": 520,
        "access_level": "internal",
    },
    "DOC-0003": {
        "document_id": "DOC-0003",
        "title": "Prometheus 지표 명세",
        "category": "specification",
        "author": "sre-team",
        "created_at": "2026-03-05T08:00:00Z",
        "updated_at": "2026-05-10T17:00:00Z",
        "version": 2,
        "status": "published",
        "tags": ["Prometheus", "Grafana", "모니터링", "SRE"],
        "summary": "MCP 서버가 노출하는 Prometheus 지표 전체 명세 및 alert rule 설명.",
        "content": (
            "# Prometheus 지표 명세\n\n"
            "## Counter\n- mcp_tool_calls_total\n- mcp_audit_events_total\n\n"
            "## Histogram\n- mcp_tool_latency_seconds\n\n"
            "## Gauge\n- mcp_active_requests\n"
        ),
        "word_count": 340,
        "access_level": "public",
    },
    "DOC-0004": {
        "document_id": "DOC-0004",
        "title": "보안 감사 정책",
        "category": "policy",
        "author": "security-team",
        "created_at": "2025-12-01T10:00:00Z",
        "updated_at": "2026-01-20T16:00:00Z",
        "version": 4,
        "status": "published",
        "tags": ["보안", "감사", "OWASP", "컴플라이언스"],
        "summary": "MCP 서버 감사 로그 수집, 보관, 무결성 검증 정책 문서.",
        "content": (
            "# 보안 감사 정책\n\n"
            "## 1. 감사 대상 이벤트\n모든 tool 호출, 권한 검사, 민감 데이터 접근.\n\n"
            "## 2. 보관 기간\n최소 2년 보관.\n\n"
            "## 3. 무결성 검증\nHMAC-SHA256 hash chain 사용.\n"
        ),
        "word_count": 890,
        "access_level": "restricted",
    },
}


# ── 조회/수정 함수 ─────────────────────────────────────────

async def get_document(doc_id: str) -> dict[str, Any] | None:
    """document_id로 문서를 반환한다. 없으면 None."""
    return DOCUMENT_DB.get(doc_id)


async def search_documents(
    category: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    tag: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """필터 조건으로 문서 목록을 반환한다 (content 제외 요약만)."""
    results = []
    for doc in DOCUMENT_DB.values():
        if category and doc["category"] != category:
            continue
        if status and doc["status"] != status:
            continue
        if tag and tag not in doc["tags"]:
            continue
        if keyword:
            kw = keyword.lower()
            if kw not in doc["title"].lower() and kw not in doc["summary"].lower():
                continue
        # content 제외 요약 반환
        summary = {k: v for k, v in doc.items() if k != "content"}
        results.append(summary)

    return results[:limit]


async def update_document(doc_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """
    문서를 업데이트한다.
    허용 필드: title, summary, content, status, tags
    """
    allowed_fields = {"title", "summary", "content", "status", "tags"}
    if doc_id not in DOCUMENT_DB:
        return {}

    doc = DOCUMENT_DB[doc_id]
    for key, value in updates.items():
        if key in allowed_fields:
            doc[key] = value

    doc["updated_at"] = datetime.now(UTC).isoformat()
    doc["version"] = doc.get("version", 1) + 1
    return {k: v for k, v in doc.items() if k != "content"}  # content 제외 반환


def list_document_ids() -> list[str]:
    """사용 가능한 모든 document_id 목록을 반환한다 (MCP resource용)."""
    return sorted(DOCUMENT_DB.keys())
