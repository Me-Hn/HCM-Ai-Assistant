-- Stage Groq as a Light chat model. Startup activates it when GROQ_API_KEY is set.
INSERT INTO model_settings
    (level, provider, model_name, input_price_per_1k, output_price_per_1k, active)
SELECT 'light', 'groq', 'openai/gpt-oss-20b', NULL, NULL, false
WHERE NOT EXISTS (
    SELECT 1 FROM model_settings
    WHERE level = 'light' AND provider = 'groq' AND model_name = 'openai/gpt-oss-20b'
);
