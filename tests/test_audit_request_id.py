"""Unit tests: audit.record_audit_event picks request_id from ContextVar."""

import uuid

import pytest

from app.context import clear_request_id, set_request_id


def _force_db_path(monkeypatch, audit):
    monkeypatch.setattr(audit.settings, "audit_enabled", True)
    monkeypatch.setattr(audit.settings, "environment", "test")
    monkeypatch.setattr(audit, "_last_event_hash", None)


@pytest.mark.asyncio
async def test_audit_uses_contextvar_when_set(monkeypatch):
    from app import audit

    _force_db_path(monkeypatch, audit)
    captured: dict = {}

    async def fake_insert(event_row):
        captured["request_id"] = event_row["request_id"]

    monkeypatch.setattr(audit, "_insert_audit_event", fake_insert)

    token = set_request_id("ctxvar-rid-1")
    try:
        await audit.record_audit_event(
            ctx=None,
            action="test.action",
            outcome="success",
            metadata={"tool": "test-tool"},
        )
    finally:
        clear_request_id(token)

    assert captured["request_id"] == "ctxvar-rid-1"


@pytest.mark.asyncio
async def test_audit_falls_back_to_uuid_when_unset(monkeypatch):
    from app import audit

    _force_db_path(monkeypatch, audit)
    captured: dict = {}

    async def fake_insert(event_row):
        captured["request_id"] = event_row["request_id"]

    monkeypatch.setattr(audit, "_insert_audit_event", fake_insert)

    await audit.record_audit_event(
        ctx=None,
        action="test.action",
        outcome="success",
        metadata={"tool": "test-tool"},
    )

    rid = captured["request_id"]
    assert rid is not None
    uuid.UUID(str(rid))
