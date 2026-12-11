CREATE TABLE IF NOT EXISTS export_settings (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL CHECK (value > 0)
);

INSERT INTO export_settings (key, value) VALUES
    ('table_row_limit', 50),
    ('file_row_limit', 1000),
    ('table_price', 2),
    ('csv_price', 5),
    ('excel_price', 5),
    ('pdf_price', 5)
ON CONFLICT (key) DO NOTHING;
