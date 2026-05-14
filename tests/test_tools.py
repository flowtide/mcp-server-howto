"""
tests/test_tools.py
Tool 핸들러 단위 테스트.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.security import (
    hash_value,
    mask_email,
    mask_phone,
    redact_output,
    validate_customer_id,
    validate_document_id,
)
from app.tools.customer import CUSTOMER_DB, get_customer, get_orders, search_customers
from app.tools.document import DOCUMENT_DB, get_document, search_documents


# ── security.py 테스트 ─────────────────────────────────────

class TestHashValue:
    def test_returns_sha256_prefix(self):
        result = hash_value("CUST-A001")
        assert result.startswith("sha256:")

    def test_same_input_same_hash(self):
        assert hash_value("test") == hash_value("test")

    def test_different_input_different_hash(self):
        assert hash_value("a") != hash_value("b")


class TestRedactOutput:
    def test_redacts_password_key(self):
        result = redact_output({"password": "secret123", "name": "홍길동"})
        assert result["password"] == "[REDACTED]"
        assert result["name"] == "홍길동"

    def test_redacts_token_key(self):
        result = redact_output({"access_token": "tok123", "id": "1"})
        assert result["access_token"] == "[REDACTED]"

    def test_nested_dict(self):
        result = redact_output({"user": {"password": "pw", "email": "a@b.com"}})
        assert result["user"]["password"] == "[REDACTED]"
        assert result["user"]["email"] == "a@b.com"

    def test_list_of_dicts(self):
        result = redact_output([{"secret": "s"}, {"name": "n"}])
        assert result[0]["secret"] == "[REDACTED]"
        assert result[1]["name"] == "n"

    def test_none_passthrough(self):
        assert redact_output(None) is None


class TestMaskEmail:
    def test_masks_email(self):
        result = mask_email("kim.cs@example.com")
        assert "@example.com" in result
        assert result.startswith("k")
        assert "**" in result


class TestValidateCustomerId:
    def test_valid_id(self):
        assert validate_customer_id("CUST-A001") == "CUST-A001"

    def test_strips_whitespace(self):
        assert validate_customer_id("  CUST-A001  ") == "CUST-A001"

    def test_invalid_format_raises(self):
        from app.errors import ValidationError
        with pytest.raises(ValidationError):
            validate_customer_id("A001")

    def test_invalid_prefix_raises(self):
        from app.errors import ValidationError
        with pytest.raises(ValidationError):
            validate_customer_id("USER-A001")


class TestValidateDocumentId:
    def test_valid_id(self):
        assert validate_document_id("DOC-0001") == "DOC-0001"

    def test_invalid_raises(self):
        from app.errors import ValidationError
        with pytest.raises(ValidationError):
            validate_document_id("0001")


# ── 고객 도메인 테스트 ─────────────────────────────────────

class TestCustomerData:
    @pytest.mark.asyncio
    async def test_get_existing_customer(self):
        result = await get_customer("CUST-A001")
        assert result is not None
        assert result["customer_id"] == "CUST-A001"
        assert result["tier"] == "gold"

    @pytest.mark.asyncio
    async def test_get_nonexistent_customer(self):
        result = await get_customer("CUST-ZZZZ")
        assert result is None

    @pytest.mark.asyncio
    async def test_search_by_tier(self):
        results = await search_customers(tier="gold")
        assert all(c["tier"] == "gold" for c in results)

    @pytest.mark.asyncio
    async def test_search_by_region(self):
        results = await search_customers(region="서울")
        assert all(c["region"] == "서울" for c in results)

    @pytest.mark.asyncio
    async def test_search_by_status(self):
        results = await search_customers(status="active")
        assert all(c["status"] == "active" for c in results)

    @pytest.mark.asyncio
    async def test_search_limit(self):
        results = await search_customers(limit=2)
        assert len(results) <= 2

    @pytest.mark.asyncio
    async def test_get_orders_existing(self):
        orders = await get_orders("CUST-A001")
        assert len(orders) > 0
        assert all("order_id" in o for o in orders)

    @pytest.mark.asyncio
    async def test_get_orders_no_orders(self):
        orders = await get_orders("CUST-B002")
        assert isinstance(orders, list)


# ── 문서 도메인 테스트 ─────────────────────────────────────

class TestDocumentData:
    @pytest.mark.asyncio
    async def test_get_existing_document(self):
        result = await get_document("DOC-0001")
        assert result is not None
        assert result["document_id"] == "DOC-0001"
        assert "content" in result

    @pytest.mark.asyncio
    async def test_get_nonexistent_document(self):
        result = await get_document("DOC-9999")
        assert result is None

    @pytest.mark.asyncio
    async def test_search_by_category(self):
        results = await search_documents(category="architecture")
        assert all(d["category"] == "architecture" for d in results)

    @pytest.mark.asyncio
    async def test_search_by_status(self):
        results = await search_documents(status="published")
        assert all(d["status"] == "published" for d in results)

    @pytest.mark.asyncio
    async def test_search_by_keyword(self):
        results = await search_documents(keyword="Prometheus")
        assert len(results) > 0

    @pytest.mark.asyncio
    async def test_search_excludes_content(self):
        results = await search_documents()
        for doc in results:
            assert "content" not in doc

    @pytest.mark.asyncio
    async def test_search_by_tag(self):
        results = await search_documents(tag="MCP")
        assert all("MCP" in d["tags"] for d in results)


# ── 감사 모듈 테스트 ───────────────────────────────────────

class TestAuditSafeMetadata:
    def test_redacts_sensitive_keys(self):
        from app.audit import safe_metadata
        result = safe_metadata({"tool": "test", "password": "pw", "token": "tok"})
        assert result["tool"] == "test"
        assert result["password"] == "[REDACTED]"
        assert result["token"] == "[REDACTED]"

    def test_empty_metadata(self):
        from app.audit import safe_metadata
        assert safe_metadata(None) == {}
        assert safe_metadata({}) == {}


class TestComputeEventHash:
    def test_returns_string(self):
        from app.audit import compute_event_hash
        h = compute_event_hash({"event_id": "test", "action": "a"}, None)
        assert isinstance(h, str)
        assert len(h) == 64  # SHA-256 hex

    def test_different_events_different_hash(self):
        from app.audit import compute_event_hash
        h1 = compute_event_hash({"action": "a"}, None)
        h2 = compute_event_hash({"action": "b"}, None)
        assert h1 != h2

    def test_prev_hash_affects_result(self):
        from app.audit import compute_event_hash
        event = {"action": "a"}
        h1 = compute_event_hash(event, None)
        h2 = compute_event_hash(event, "previous_hash")
        assert h1 != h2
