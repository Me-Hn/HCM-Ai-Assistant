CREATE TABLE IF NOT EXISTS provider_connections (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    company_id TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (provider IN ('groq', 'gemini', 'qwen', 'openai_compatible')),
    display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
    encrypted_api_key BYTEA NOT NULL,
    key_suffix TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'configured' CHECK (status IN ('configured', 'tested', 'needs_attention')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, id)
);

CREATE TABLE IF NOT EXISTS company_model_assignments (
    company_id TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('simple', 'medium', 'complex', 'fallback')),
    connection_id BIGINT NOT NULL,
    model_name TEXT NOT NULL CHECK (length(trim(model_name)) > 0),
    fallback_max_complexity TEXT CHECK (fallback_max_complexity IN ('simple', 'medium', 'complex')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, tier),
    FOREIGN KEY (company_id, connection_id)
        REFERENCES provider_connections (company_id, id) ON DELETE RESTRICT,
    CHECK ((tier = 'fallback') = (fallback_max_complexity IS NOT NULL))
);

ALTER TABLE usage_records DROP CONSTRAINT IF EXISTS usage_records_level_check;
ALTER TABLE usage_records ADD CONSTRAINT usage_records_level_check
    CHECK (level IN ('light', 'strong', 'simple', 'medium', 'complex', 'fallback'));
ALTER TABLE usage_records ADD COLUMN IF NOT EXISTS complexity TEXT;
ALTER TABLE usage_records ADD COLUMN IF NOT EXISTS classification_reason TEXT;
ALTER TABLE usage_records ADD COLUMN IF NOT EXISTS selected_tier TEXT;
ALTER TABLE usage_records ADD COLUMN IF NOT EXISTS provider_status TEXT;
