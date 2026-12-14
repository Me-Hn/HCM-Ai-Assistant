-- A company can use a different Light model without changing the global default.
ALTER TABLE company_settings ADD COLUMN IF NOT EXISTS light_model_id BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'company_settings_light_model_id_fkey'
          AND conrelid = 'company_settings'::regclass
    ) THEN
        ALTER TABLE company_settings
            ADD CONSTRAINT company_settings_light_model_id_fkey
            FOREIGN KEY (light_model_id) REFERENCES model_settings(id) ON DELETE RESTRICT;
    END IF;
END;
$$;

-- Keep Gemini available as a choice without changing the active global model.
INSERT INTO model_settings
    (level, provider, model_name, input_price_per_1k, output_price_per_1k, active)
SELECT 'light', 'gemini', 'gemini-3.5-flash-lite', NULL, NULL, false
WHERE NOT EXISTS (
    SELECT 1 FROM model_settings
    WHERE level = 'light' AND provider = 'gemini'
      AND model_name = 'gemini-3.5-flash-lite'
);
