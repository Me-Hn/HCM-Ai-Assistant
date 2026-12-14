CREATE TABLE IF NOT EXISTS usage_insight_settings (
    id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    warning_percent NUMERIC(5,2) NOT NULL DEFAULT 20 CHECK (warning_percent BETWEEN 0 AND 100),
    critical_percent NUMERIC(5,2) NOT NULL DEFAULT 5 CHECK (critical_percent BETWEEN 0 AND 100),
    CHECK (critical_percent <= warning_percent)
);
INSERT INTO usage_insight_settings (id) VALUES (TRUE) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS low_credit_notifications (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    company_id TEXT NOT NULL,
    employee_id TEXT,
    level TEXT NOT NULL CHECK (level IN ('warning', 'critical', 'empty')),
    credit_cycle TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE NULLS NOT DISTINCT (company_id, employee_id, level, credit_cycle)
);
