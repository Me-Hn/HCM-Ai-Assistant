# Usage insights implementation

The React routes are `/owner/usage` for the Product Owner and `/usage` for a Credit Manager. The API lives under `/usage/admin/*` and `/usage/company/*`. The existing mock identity service supplies the role and company ID. Company endpoints never accept a company ID.

Run the additive migration with `docker compose exec -T agent python -m scripts.migrate`. In local mock mode, run `docker compose exec -T agent python -m scripts.seed_usage_insights` to add idempotent fake calls, including failed calls, missing token counts, and a low-credit company. The seed is for development only.

Call and token counts come from Postgres `usage_records`. Credits and current balances come from the existing immutable credit ledger and credit connector. In this repository, the connector is JSON backed in mock mode; the real HCM credit connector has not been implemented. The dashboard does not cache balances. Credits shown as “left” are current balances; “given” and “used” refer to the selected dates.

Low-credit thresholds are stored in `usage_insight_settings` (20% warning, 5% critical by default). `low_credit_notifications` is a database notification record with one row per level and allocation cycle; a new credit grant or employee assignment starts a new cycle. The API marks the first notice as new, and the React dashboard shows that in-app notification. The shared Credit Manager layout shows the current warning on every authorized page. There is no external email or push delivery integration in this repository.
