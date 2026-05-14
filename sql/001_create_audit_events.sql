-- ────────────────────────────────────────────────────────
-- 001_create_audit_events.sql
-- MCP 서버 감사 이벤트 테이블 초기화
-- ────────────────────────────────────────────────────────

-- Grafana 전용 read-only 계정 생성
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'grafana_readonly') THEN
        CREATE ROLE grafana_readonly LOGIN PASSWORD 'readonly_pass_2024';
    END IF;
END
$$;

-- 감사 이벤트 테이블
CREATE TABLE IF NOT EXISTS audit_events (
    id               BIGSERIAL    PRIMARY KEY,
    event_id         UUID         NOT NULL UNIQUE,
    occurred_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    request_id       TEXT         NOT NULL,
    actor_id_hash    TEXT,
    actor_type       TEXT         NOT NULL DEFAULT 'unknown',
    source_ip_hash   TEXT,
    action           TEXT         NOT NULL,
    resource_type    TEXT,
    resource_id_hash TEXT,
    tool_name        TEXT,
    outcome          TEXT         NOT NULL,   -- success | denied | error | validation_failed
    reason           TEXT,
    metadata         JSONB        NOT NULL DEFAULT '{}'::jsonb,
    prev_hash        TEXT,
    event_hash       TEXT         NOT NULL
);

-- 인덱스
CREATE INDEX IF NOT EXISTS idx_audit_events_occurred_at
    ON audit_events (occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_events_action_outcome
    ON audit_events (action, outcome, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_events_resource
    ON audit_events (resource_type, resource_id_hash, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_events_actor
    ON audit_events (actor_id_hash, occurred_at DESC);

-- Append-only 트리거: UPDATE/DELETE 차단
CREATE OR REPLACE FUNCTION prevent_audit_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only: UPDATE and DELETE are not allowed';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_no_update ON audit_events;
CREATE TRIGGER audit_no_update
    BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION prevent_audit_mutation();

-- grafana_readonly 권한: SELECT only
GRANT CONNECT ON DATABASE mcp_audit TO grafana_readonly;
GRANT USAGE   ON SCHEMA public       TO grafana_readonly;
GRANT SELECT  ON audit_events        TO grafana_readonly;

-- 예시 감사 데이터 (개발/테스트용)
INSERT INTO audit_events (
    event_id, occurred_at, request_id,
    actor_id_hash, actor_type,
    action, resource_type, resource_id_hash, tool_name,
    outcome, metadata, event_hash
) VALUES
(
    gen_random_uuid(), now() - interval '10 minutes',
    'req-sample-001',
    'sha256:abc123dev', 'user',
    'customer.lookup', 'customer',
    'sha256:cust_a001_hash', 'lookup_customer',
    'success', '{"tool":"lookup_customer"}'::jsonb,
    'sample_hash_001'
),
(
    gen_random_uuid(), now() - interval '8 minutes',
    'req-sample-002',
    'sha256:abc123dev', 'user',
    'customer.search', 'customer',
    NULL, 'search_customers',
    'success', '{"tool":"search_customers","result_count":3}'::jsonb,
    'sample_hash_002'
),
(
    gen_random_uuid(), now() - interval '5 minutes',
    'req-sample-003',
    'sha256:unknown_actor', 'user',
    'customer.lookup', 'customer',
    'sha256:cust_b002_hash', 'lookup_customer',
    'denied', '{"tool":"lookup_customer"}'::jsonb,
    'sample_hash_003'
),
(
    gen_random_uuid(), now() - interval '2 minutes',
    'req-sample-004',
    'sha256:abc123dev', 'user',
    'document.lookup', 'document',
    'sha256:doc_0001_hash', 'lookup_document',
    'success', '{"tool":"lookup_document"}'::jsonb,
    'sample_hash_004'
),
(
    gen_random_uuid(), now() - interval '1 minute',
    'req-sample-005',
    'sha256:abc123dev', 'user',
    'document.update', 'document',
    'sha256:doc_0002_hash', 'update_document',
    'success', '{"tool":"update_document","updated_fields":["status"]}'::jsonb,
    'sample_hash_005'
)
ON CONFLICT (event_id) DO NOTHING;
