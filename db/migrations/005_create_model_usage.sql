CREATE TABLE IF NOT EXISTS model_settings (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    level TEXT NOT NULL CHECK (level IN ('light', 'strong')),
    provider TEXT NOT NULL CHECK (length(trim(provider)) > 0),
    model_name TEXT NOT NULL CHECK (length(trim(model_name)) > 0),
    input_price_per_1k NUMERIC(18, 8) NOT NULL DEFAULT 0 CHECK (input_price_per_1k >= 0),
    output_price_per_1k NUMERIC(18, 8) NOT NULL DEFAULT 0 CHECK (output_price_per_1k >= 0),
    active BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS model_settings_one_active_per_level
    ON model_settings (level) WHERE active;

CREATE TABLE IF NOT EXISTS company_settings (
    company_id TEXT PRIMARY KEY,
    strong_allowed BOOLEAN NOT NULL DEFAULT FALSE,
    auto_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    strong_for_personal_data BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS usage_records (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    company_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    task_type TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('light', 'strong')),
    provider TEXT NOT NULL,
    model_name TEXT,
    routing_reason TEXT NOT NULL,
    input_tokens INTEGER CHECK (input_tokens >= 0),
    output_tokens INTEGER CHECK (output_tokens >= 0),
    total_tokens INTEGER CHECK (total_tokens >= 0),
    cost_estimate NUMERIC(18, 8),
    response_ms INTEGER NOT NULL CHECK (response_ms >= 0),
    success BOOLEAN NOT NULL,
    fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    fallback_reason TEXT
);

CREATE INDEX IF NOT EXISTS usage_records_company_time
    ON usage_records (company_id, created_at);
CREATE INDEX IF NOT EXISTS usage_records_model_time
    ON usage_records (model_name, created_at);

CREATE OR REPLACE FUNCTION prevent_usage_record_changes()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'usage records are append-only';
END;
$$;

DROP TRIGGER IF EXISTS usage_records_append_only ON usage_records;
CREATE TRIGGER usage_records_append_only
BEFORE UPDATE OR DELETE ON usage_records
FOR EACH ROW EXECUTE FUNCTION prevent_usage_record_changes();
