"""Optional, idempotent demo data for the existing mock credit connector and Postgres."""

from datetime import datetime, timedelta, timezone
from uuid import uuid5, NAMESPACE_URL

import psycopg

from app.config import get_settings
from app.connectors import get_credit_connector


def main() -> None:
    if get_settings().data_mode != "mock":
        raise RuntimeError("Usage insight demo data is available only in mock mode")
    connector = get_credit_connector()
    with connector.transaction():
        company = next((item for item in connector.list_companies()
                        if item["name"] == "Insights Demo Low Credits"), None)
        if company is None:
            company = connector.register_company("Insights Demo Low Credits")
            connector.save_company_pool(company["id"], 3)
            request_id = str(uuid5(NAMESPACE_URL, "insights-demo-low-credit-call"))
            now = datetime.now(timezone.utc).isoformat()
            connector.append_ledger_entry({"id": str(uuid5(NAMESPACE_URL, "insights-demo-grant")),
                "time": now, "type": "given", "company_id": company["id"],
                "user_id": "product-owner", "amount": 100, "balance_after": 100,
                "request_id": str(uuid5(NAMESPACE_URL, "insights-demo-grant-request"))})
            connector.append_ledger_entry({"id": str(uuid5(NAMESPACE_URL, "insights-demo-charge")),
                "time": now, "type": "charged", "company_id": company["id"],
                "user_id": "demo-user", "amount": 97, "balance_after": 3,
                "funding_source": "company_pool", "request_id": request_id})
    base = datetime.now(timezone.utc)
    samples = [
        ("company-a", "groq", "demo-light", True, 100, 40, False),
        ("company-a", "groq", "demo-light", False, None, None, False),
        ("company-b", "qwen", "demo-qwen", True, 70, 20, True),
        (company["id"], "groq", "demo-light", True, 30, 10, False),
        (company["id"], "groq", "demo-light", False, None, None, False),
    ]
    with psycopg.connect(get_settings().database_url) as connection:
        for index, (cid, provider, model, success, input_tokens, output_tokens, fallback) in enumerate(samples):
            request_id = uuid5(NAMESPACE_URL, "insights-demo-low-credit-call" if index == 3 else f"insights-demo-call-{index}")
            connection.execute("""INSERT INTO usage_records
                (request_id, created_at, company_id, user_id, task_type, level, provider,
                 model_name, routing_reason, input_tokens, output_tokens, total_tokens,
                 response_ms, success, fallback_used, fallback_reason, provider_status)
                 SELECT %s, %s, %s, 'demo-user', 'policy_question', 'light', %s,
                        %s, 'demo routing', %s, %s, %s, 250, %s, %s, %s, %s
                 WHERE NOT EXISTS (SELECT 1 FROM usage_records WHERE request_id = %s)""",
                (request_id, base - timedelta(days=index), cid, provider, model,
                 input_tokens, output_tokens,
                 input_tokens + output_tokens if input_tokens is not None and output_tokens is not None else None,
                 success, fallback, "Primary provider unavailable" if fallback else None,
                 "Model unavailable" if not success else None, request_id))
    print(f"Seeded usage insight demo rows; low-credit company: {company['id']}")


if __name__ == "__main__":
    main()
