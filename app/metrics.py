"""
app/metrics.py
Prometheus 지표 정의.
label에 개인정보(user_id, email, customer_id 등)를 절대 포함하지 않는다.
"""

from prometheus_client import Counter, Gauge, Histogram, Info

from app.settings import settings

# ── 서비스 메타데이터 ──────────────────────────────────────
SERVICE_INFO = Info(
    "mcp_service_info",
    "MCP service build and runtime information",
)
SERVICE_INFO.info({
    "service_name": settings.service_name,
    "version": settings.service_version,
    "environment": settings.environment,
})

# ── Tool 호출 지표 ─────────────────────────────────────────
MCP_TOOL_CALLS = Counter(
    "mcp_tool_calls_total",
    "Total MCP tool calls",
    ["tool", "outcome"],          # outcome: success | denied | error | validation_failed
)

MCP_TOOL_LATENCY = Histogram(
    "mcp_tool_latency_seconds",
    "MCP tool execution latency in seconds",
    ["tool"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

MCP_ACTIVE_REQUESTS = Gauge(
    "mcp_active_requests",
    "Number of currently active MCP requests",
)

# ── 감사 지표 ──────────────────────────────────────────────
MCP_AUDIT_EVENTS = Counter(
    "mcp_audit_events_total",
    "Total audit events emitted by the MCP server",
    ["action", "outcome"],
)

MCP_AUDIT_WRITE_ERRORS = Counter(
    "mcp_audit_write_errors_total",
    "Total failures when writing audit events to the audit store",
)

# ── 외부 의존성 지표 ───────────────────────────────────────
MCP_EXTERNAL_DEPENDENCY_ERRORS = Counter(
    "mcp_external_dependency_errors_total",
    "Errors from external dependencies",
    ["dependency", "error_type"],  # dependency: postgres | redis | external_api
)

MCP_DEPENDENCY_LATENCY = Histogram(
    "mcp_dependency_latency_seconds",
    "Latency of external dependency calls",
    ["dependency"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 2.5, 5),
)
