"""
app/tools/customer.py
고객 도메인 예시 데이터 및 조회 로직.

실제 운영에서는 ctx.request_context.lifespan_context["db_pool"]에서
asyncpg pool을 꺼내 쿼리한다.
예시 데이터는 CUSTOMER_DB dict로 대체한다.
"""

from __future__ import annotations

from typing import Any

# ── 예시 데이터 ────────────────────────────────────────────
# customer_id → 고객 정보
CUSTOMER_DB: dict[str, dict[str, Any]] = {
    "CUST-A001": {
        "customer_id": "CUST-A001",
        "name": "김철수",
        "email": "kim.cs@example.com",
        "phone": "010-1234-5678",
        "tier": "gold",
        "region": "서울",
        "signup_date": "2022-03-15",
        "total_orders": 47,
        "lifetime_value_krw": 3_850_000,
        "tags": ["VIP", "재구매고객"],
        "status": "active",
    },
    "CUST-B002": {
        "customer_id": "CUST-B002",
        "name": "이영희",
        "email": "lee.yh@example.com",
        "phone": "010-9876-5432",
        "tier": "silver",
        "region": "부산",
        "signup_date": "2023-07-01",
        "total_orders": 12,
        "lifetime_value_krw": 980_000,
        "tags": ["신규고객"],
        "status": "active",
    },
    "CUST-C003": {
        "customer_id": "CUST-C003",
        "name": "박민준",
        "email": "park.mj@example.com",
        "phone": "010-5555-0000",
        "tier": "bronze",
        "region": "대구",
        "signup_date": "2021-11-20",
        "total_orders": 3,
        "lifetime_value_krw": 150_000,
        "tags": [],
        "status": "dormant",
    },
    "CUST-D004": {
        "customer_id": "CUST-D004",
        "name": "최지은",
        "email": "choi.je@example.com",
        "phone": "010-7777-3333",
        "tier": "platinum",
        "region": "서울",
        "signup_date": "2020-01-05",
        "total_orders": 215,
        "lifetime_value_krw": 28_500_000,
        "tags": ["VIP", "장기고객", "프리미엄"],
        "status": "active",
    },
    "CUST-E005": {
        "customer_id": "CUST-E005",
        "name": "정도현",
        "email": "jung.dh@example.com",
        "phone": "010-2222-9999",
        "tier": "silver",
        "region": "인천",
        "signup_date": "2024-02-14",
        "total_orders": 8,
        "lifetime_value_krw": 620_000,
        "tags": ["신규고객"],
        "status": "active",
    },
}

# ── 주문 예시 데이터 ───────────────────────────────────────
ORDERS_DB: dict[str, list[dict[str, Any]]] = {
    "CUST-A001": [
        {"order_id": "ORD-10001", "date": "2024-11-01", "amount_krw": 120_000, "status": "delivered", "items": ["노트북 파우치", "마우스패드"]},
        {"order_id": "ORD-10002", "date": "2024-12-15", "amount_krw": 350_000, "status": "delivered", "items": ["무선 키보드"]},
        {"order_id": "ORD-10003", "date": "2025-01-22", "amount_krw": 89_000,  "status": "returned",  "items": ["USB 허브"]},
    ],
    "CUST-D004": [
        {"order_id": "ORD-20001", "date": "2025-01-05", "amount_krw": 1_500_000, "status": "delivered", "items": ["모니터암", "4K 모니터"]},
        {"order_id": "ORD-20002", "date": "2025-03-10", "amount_krw": 890_000,   "status": "delivered", "items": ["NAS 스토리지"]},
    ],
}


# ── 조회 함수 ──────────────────────────────────────────────

async def get_customer(customer_id: str) -> dict[str, Any] | None:
    """customer_id로 고객 정보를 반환한다. 없으면 None."""
    return CUSTOMER_DB.get(customer_id)


async def search_customers(
    tier: str | None = None,
    region: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """필터 조건으로 고객 목록을 반환한다."""
    results = list(CUSTOMER_DB.values())

    if tier:
        results = [c for c in results if c["tier"] == tier]
    if region:
        results = [c for c in results if c["region"] == region]
    if status:
        results = [c for c in results if c["status"] == status]
    if keyword:
        kw = keyword.lower()
        results = [
            c for c in results
            if kw in c["name"].lower() or kw in c["email"].lower()
        ]

    return results[:limit]


async def get_orders(customer_id: str) -> list[dict[str, Any]]:
    """customer_id의 주문 목록을 반환한다."""
    return ORDERS_DB.get(customer_id, [])


def list_customer_ids() -> list[str]:
    """사용 가능한 모든 customer_id 목록을 반환한다 (MCP resource용)."""
    return sorted(CUSTOMER_DB.keys())
