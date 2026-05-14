"""
app/mcp_server.py
FastMCP 서버 정의.

Tools:
  - lookup_customer     고객 단건 조회
  - search_customers    고객 목록 검색
  - get_customer_orders 고객 주문 내역 조회
  - lookup_document     문서 단건 조회
  - search_documents    문서 목록 검색
  - update_document     문서 업데이트

Resources:
  - customers://list    전체 customer_id 목록
  - documents://list    전체 document_id 목록

Prompts:
  - customer_summary_prompt  고객 요약 분석 프롬프트
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context, FastMCP

from app.audit import record_audit_event
from app.errors import NotFoundError, ValidationError
from app.metrics import MCP_TOOL_CALLS, MCP_TOOL_LATENCY
from app.security import (
    hash_value,
    redact_output,
    require_permission,
    validate_customer_id,
    validate_document_id,
)
from app.tools.customer import (
    get_customer,
    get_orders,
    list_customer_ids,
    search_customers as _search_customers,
)
from app.tools.document import (
    get_document,
    list_document_ids,
    search_documents as _search_documents,
    update_document as _update_document,
)

mcp = FastMCP(
    "mcp-server-howto",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
)


# ═══════════════════════════════════════════════════════════
# TOOLS — 고객 도메인
# ═══════════════════════════════════════════════════════════

@mcp.tool()
async def lookup_customer(customer_id: str, ctx: Context) -> dict[str, Any]:
    """
    고객 식별자(CUST-XXXX)로 고객 요약 정보를 조회한다.
    
    Args:
        customer_id: 조회할 고객 ID (예: CUST-A001)
    
    Returns:
        고객 기본 정보 dict. 민감 필드(phone, email)는 마스킹된다.
    """
    tool_name = "lookup_customer"
    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "customer:read")
            customer_id = validate_customer_id(customer_id)

            result = await get_customer(customer_id)
            if result is None:
                raise NotFoundError("customer", customer_id)

            await record_audit_event(
                ctx=ctx,
                action="customer.lookup",
                resource_type="customer",
                resource_id_hash=hash_value(customer_id),
                outcome="success",
                metadata={"tool": tool_name},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return redact_output(result)

        except PermissionError as exc:
            await record_audit_event(ctx=ctx, action="customer.lookup",
                resource_type="customer", resource_id_hash=hash_value(customer_id),
                outcome="denied", reason=str(exc), metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except (ValidationError, NotFoundError) as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="validation_failed").inc()
            raise ValueError(str(exc)) from exc

        except Exception as exc:
            await record_audit_event(ctx=ctx, action="customer.lookup",
                resource_type="customer", resource_id_hash=hash_value(customer_id),
                outcome="error", reason=type(exc).__name__, metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise


@mcp.tool()
async def search_customers(
    ctx: Context,
    tier: str | None = None,
    region: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    조건으로 고객 목록을 검색한다.
    
    Args:
        tier:    등급 필터 (gold | silver | bronze | platinum)
        region:  지역 필터 (예: 서울, 부산)
        status:  상태 필터 (active | dormant)
        keyword: 이름 또는 이메일 검색어
        limit:   최대 반환 수 (기본 10, 최대 50)
    
    Returns:
        고객 정보 목록. 민감 필드 마스킹 적용.
    """
    tool_name = "search_customers"
    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "customer:read")
            limit = min(max(1, limit), 50)

            results = await _search_customers(
                tier=tier, region=region, status=status,
                keyword=keyword, limit=limit,
            )

            await record_audit_event(
                ctx=ctx, action="customer.search", resource_type="customer",
                outcome="success",
                metadata={"tool": tool_name, "result_count": len(results)},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return [redact_output(c) for c in results]

        except PermissionError as exc:
            await record_audit_event(ctx=ctx, action="customer.search",
                resource_type="customer", outcome="denied",
                reason=str(exc), metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except Exception as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise


@mcp.tool()
async def get_customer_orders(customer_id: str, ctx: Context) -> dict[str, Any]:
    """
    고객의 주문 내역을 조회한다.
    
    Args:
        customer_id: 조회할 고객 ID (예: CUST-A001)
    
    Returns:
        {"customer_id": ..., "order_count": ..., "orders": [...]}
    """
    tool_name = "get_customer_orders"
    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "customer:read")
            customer_id = validate_customer_id(customer_id)

            customer = await get_customer(customer_id)
            if customer is None:
                raise NotFoundError("customer", customer_id)

            orders = await get_orders(customer_id)

            await record_audit_event(
                ctx=ctx, action="customer.orders.lookup",
                resource_type="customer",
                resource_id_hash=hash_value(customer_id),
                outcome="success",
                metadata={"tool": tool_name, "order_count": len(orders)},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return {
                "customer_id": customer_id,
                "customer_name": customer["name"],
                "order_count": len(orders),
                "orders": orders,
            }

        except PermissionError as exc:
            await record_audit_event(ctx=ctx, action="customer.orders.lookup",
                resource_type="customer", resource_id_hash=hash_value(customer_id),
                outcome="denied", reason=str(exc), metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except (ValidationError, NotFoundError) as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="validation_failed").inc()
            raise ValueError(str(exc)) from exc

        except Exception as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise


# ═══════════════════════════════════════════════════════════
# TOOLS — 문서 도메인
# ═══════════════════════════════════════════════════════════

@mcp.tool()
async def lookup_document(document_id: str, ctx: Context) -> dict[str, Any]:
    """
    문서 ID(DOC-XXXX)로 문서 전체 내용을 조회한다.
    
    Args:
        document_id: 조회할 문서 ID (예: DOC-0001)
    
    Returns:
        문서 전체 dict (content 포함).
    """
    tool_name = "lookup_document"
    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "document:read")
            document_id = validate_document_id(document_id)

            result = await get_document(document_id)
            if result is None:
                raise NotFoundError("document", document_id)

            await record_audit_event(
                ctx=ctx, action="document.lookup",
                resource_type="document",
                resource_id_hash=hash_value(document_id),
                outcome="success",
                metadata={"tool": tool_name},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return redact_output(result)

        except PermissionError as exc:
            await record_audit_event(ctx=ctx, action="document.lookup",
                resource_type="document", resource_id_hash=hash_value(document_id),
                outcome="denied", reason=str(exc), metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except (ValidationError, NotFoundError) as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="validation_failed").inc()
            raise ValueError(str(exc)) from exc

        except Exception as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise


@mcp.tool()
async def search_documents(
    ctx: Context,
    category: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    tag: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    조건으로 문서 목록을 검색한다 (content 제외 요약 반환).
    
    Args:
        category: 카테고리 필터 (architecture | guide | specification | policy)
        status:   상태 필터 (published | draft)
        keyword:  제목 또는 요약 검색어
        tag:      태그 검색 (예: MCP, SRE)
        limit:    최대 반환 수 (기본 10)
    """
    tool_name = "search_documents"
    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "document:read")
            limit = min(max(1, limit), 50)

            results = await _search_documents(
                category=category, status=status,
                keyword=keyword, tag=tag, limit=limit,
            )

            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return results

        except PermissionError as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except Exception as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise


@mcp.tool()
async def update_document(
    document_id: str,
    ctx: Context,
    title: str | None = None,
    summary: str | None = None,
    status: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """
    문서를 업데이트한다. (쓰기 권한 필요)
    
    Args:
        document_id: 수정할 문서 ID (예: DOC-0001)
        title:   새 제목
        summary: 새 요약
        status:  새 상태 (published | draft)
        tags:    새 태그 목록
    
    Returns:
        업데이트된 문서 메타데이터 (content 제외).
    """
    tool_name = "update_document"
    with MCP_TOOL_LATENCY.labels(tool=tool_name).time():
        try:
            require_permission(ctx, "document:write")
            document_id = validate_document_id(document_id)

            updates: dict[str, Any] = {}
            if title   is not None: updates["title"]   = title
            if summary is not None: updates["summary"] = summary
            if status  is not None: updates["status"]  = status
            if tags    is not None: updates["tags"]    = tags

            if not updates:
                raise ValidationError("업데이트할 필드가 없습니다.")

            result = await _update_document(document_id, updates)
            if not result:
                raise NotFoundError("document", document_id)

            await record_audit_event(
                ctx=ctx, action="document.update",
                resource_type="document",
                resource_id_hash=hash_value(document_id),
                outcome="success",
                metadata={"tool": tool_name, "updated_fields": list(updates.keys())},
            )
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="success").inc()
            return result

        except PermissionError as exc:
            await record_audit_event(ctx=ctx, action="document.update",
                resource_type="document", resource_id_hash=hash_value(document_id),
                outcome="denied", reason=str(exc), metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="denied").inc()
            raise

        except (ValidationError, NotFoundError) as exc:
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="validation_failed").inc()
            raise ValueError(str(exc)) from exc

        except Exception as exc:
            await record_audit_event(ctx=ctx, action="document.update",
                resource_type="document", resource_id_hash=hash_value(document_id),
                outcome="error", reason=type(exc).__name__, metadata={"tool": tool_name})
            MCP_TOOL_CALLS.labels(tool=tool_name, outcome="error").inc()
            raise


# ═══════════════════════════════════════════════════════════
# RESOURCES
# ═══════════════════════════════════════════════════════════

@mcp.resource("customers://list")
def list_customers_resource() -> str:
    """사용 가능한 고객 ID 목록을 반환한다."""
    ids = list_customer_ids()
    lines = ["# 사용 가능한 고객 ID 목록", ""]
    lines += [f"- {cid}" for cid in ids]
    lines += ["", f"총 {len(ids)}건"]
    return "\n".join(lines)


@mcp.resource("documents://list")
def list_documents_resource() -> str:
    """사용 가능한 문서 ID 목록을 반환한다."""
    ids = list_document_ids()
    lines = ["# 사용 가능한 문서 ID 목록", ""]
    lines += [f"- {did}" for did in ids]
    lines += ["", f"총 {len(ids)}건"]
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════
# PROMPTS
# ═══════════════════════════════════════════════════════════

@mcp.prompt()
def customer_summary_prompt(customer_id: str) -> str:
    """
    특정 고객에 대한 종합 분석 프롬프트를 생성한다.
    
    Args:
        customer_id: 분석할 고객 ID
    """
    return (
        f"다음 customer_id에 해당하는 고객의 종합 분석을 수행하라: {customer_id}\n\n"
        "1. lookup_customer 도구로 고객 기본 정보를 조회하라.\n"
        "2. get_customer_orders 도구로 주문 내역을 조회하라.\n"
        "3. 고객 등급(tier), 거래 금액, 주문 패턴을 바탕으로 이탈 위험도를 평가하라.\n"
        "4. 맞춤형 리텐션 전략 3가지를 제안하라.\n"
        "5. 분석 결과를 마크다운 테이블로 요약하라.\n"
    )


@mcp.prompt()
def document_review_prompt(document_id: str) -> str:
    """
    특정 문서에 대한 리뷰 프롬프트를 생성한다.
    
    Args:
        document_id: 리뷰할 문서 ID
    """
    return (
        f"다음 document_id에 해당하는 문서를 리뷰하라: {document_id}\n\n"
        "1. lookup_document 도구로 문서 전체 내용을 조회하라.\n"
        "2. 문서의 명확성, 완성도, 기술적 정확성을 평가하라.\n"
        "3. 누락된 섹션이나 보완이 필요한 부분을 지적하라.\n"
        "4. 개선 제안 사항을 항목별로 정리하라.\n"
    )
