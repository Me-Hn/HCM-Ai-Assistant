-- Stage Qwen3 as the Light chat model. The startup migration command activates
-- it only after QWEN3_BASE_URL is configured.
ALTER TABLE model_settings ALTER COLUMN input_price_per_1k DROP NOT NULL;
ALTER TABLE model_settings ALTER COLUMN output_price_per_1k DROP NOT NULL;
ALTER TABLE model_settings ALTER COLUMN input_price_per_1k DROP DEFAULT;
ALTER TABLE model_settings ALTER COLUMN output_price_per_1k DROP DEFAULT;

INSERT INTO model_settings
    (level, provider, model_name, input_price_per_1k, output_price_per_1k, active)
SELECT 'light', 'qwen', 'qwen3', NULL, NULL, false
WHERE NOT EXISTS (
    SELECT 1 FROM model_settings
    WHERE level = 'light' AND provider = 'qwen' AND model_name = 'qwen3'
);
