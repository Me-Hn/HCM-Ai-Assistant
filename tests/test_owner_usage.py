"""Owner usage views enforce roles and derive totals from stored rows."""

import asyncio
from contextlib import nullcontext
from uuid import uuid4

import httpx
import psycopg
from fastapi import Request

from app.auth import Identity, Role, get_current_user
from app.config import get_settings
from app.main import app


def request(path: str, role: Role) -> httpx.Response:
    async def run():
        async def current_user(req: Request):
            user = Identity(user_id="test-user", company_id="platform", role=role)
            req.state.identity = user
            return user

        app.dependency_overrides[get_current_user] = current_user
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://app.test",
            ) as client:
                return await client.get(path)
        finally:
            app.dependency_overrides.clear()

    return asyncio.run(run())


def test_owner_usage_roles_filters_totals_and_dynamic_model():
    company = f"usage-test-{uuid4()}"
    with psycopg.connect(get_settings().database_url) as connection:
        connection.execute(
            """INSERT INTO usage_records
                (request_id, company_id, user_id, task_type, level, provider,
                 model_name, routing_reason, input_tokens, output_tokens,
                 total_tokens, cost_estimate, response_ms, success)
                VALUES (%s, %s, 'employee', 'policy_question', 'light', 'qwen',
                        'provider-new-version', 'policy -> Light', 10, 5, 15, 0.01, 100, true),
                       (%s, %s, 'employee', 'policy_question', 'light', 'qwen',
                        'provider-new-version', 'policy -> Light', 20, 5, 25, 0.02, 120, false)
            """, (uuid4(), company, uuid4(), company),
        )
    assert request("/owner/usage", Role.EMPLOYEE).status_code == 403
    assert request("/owner/usage/summary", Role.CREDIT_MANAGER).status_code == 403
    assert request("/owner/usage/alerts", Role.EMPLOYEE).status_code == 403

    query = f"company_id={company}&model_name=provider-new-version"
    listed = request(f"/owner/usage?{query}", Role.PRODUCT_OWNER)
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert len(listed.json()["items"]) == 2
    summary = request(f"/owner/usage/summary?{query}", Role.PRODUCT_OWNER)
    assert summary.status_code == 200
    assert summary.json()["totals"]["total_tokens"] == 40
    assert summary.json()["totals"]["input_tokens"] == 30
    assert summary.json()["totals"]["output_tokens"] == 10
    assert float(summary.json()["totals"]["cost_estimate"]) == 0.03
    assert summary.json()["by_model_company_day"][0]["model_name"] == "provider-new-version"
    grouped = summary.json()["by_company_model"][0]
    assert grouped["company_id"] == company
    assert grouped["provider"] == "qwen"
    assert (grouped["input_tokens"], grouped["output_tokens"]) == (30, 10)
    assert request(f"/owner/usage/summary?company_id={company}&provider=groq", Role.PRODUCT_OWNER).json()["totals"]["calls"] == 0


def test_company_credit_usage_uses_employee_charges_and_scopes_model_calls(monkeypatch):
    from app.api import owner_usage
    from app.usage import credit_summary

    request_id = uuid4()
    other_request_id = uuid4()
    companies = [
        {"id": "company-a", "name": "Acme", "credit_pool": 0},
        {"id": "company-b", "name": "Bravo", "credit_pool": 0},
    ]
    people = {
        "company-a": [
            {"id": "employee-a", "name": "Alice", "role": "employee", "credit_balance": 0},
            {"id": "manager-a", "name": "Manager", "role": "credit_manager", "credit_balance": 0},
        ],
        "company-b": [{"id": "employee-b", "name": "Bob", "role": "employee", "credit_balance": 0}],
    }
    def charge(entry_id, company_id, user_id, amount, operation_id):
        return {"id": entry_id, "time": "2026-12-12T12:00:00Z", "type": "charged",
                "company_id": company_id, "user_id": user_id, "amount": amount,
                "request_id": str(operation_id)}
    entries = [
        charge("one", "company-a", "employee-a", 7, request_id),
        charge("refunded", "company-a", "employee-a", 5, uuid4()),
        {"id": "refund", "time": "2026-12-13T00:00:00Z", "type": "refunded",
         "company_id": "company-a", "user_id": "employee-a", "amount": 5,
         "charge_id": "refunded", "request_id": str(uuid4())},
        charge("manager", "company-a", "manager-a", 11, uuid4()),
        charge("other", "company-b", "employee-b", 3, other_request_id),
    ]
    class Connector:
        def transaction(self):
            return nullcontext()

        def list_companies(self):
            return companies

        def list_company_employees(self, company_id):
            return people[company_id]

        def get_ledger_entries(self):
            return entries

    connector = Connector()
    monkeypatch.setattr(credit_summary, "get_credit_connector", lambda: connector)
    monkeypatch.setattr(owner_usage, "get_credit_connector", lambda: connector)
    with psycopg.connect(get_settings().database_url) as connection:
        connection.execute(
            """INSERT INTO usage_records (request_id, company_id, user_id, task_type,
                level, provider, model_name, routing_reason, response_ms, success)
                VALUES (%s, 'company-a', 'employee-a', 'policy_question', 'light',
                    'groq', 'model-a', 'test', 1, true),
                   (%s, 'company-b', 'employee-b', 'policy_question', 'light',
                    'groq', 'model-b', 'test', 1, true),
                   (%s, 'company-a', 'unrelated', 'policy_question', 'light',
                    'groq', 'model-c', 'test', 1, true)""",
            (request_id, request_id, request_id),
        )
    for role in (Role.EMPLOYEE, Role.CREDIT_MANAGER):
        assert request("/owner/usage/credits", role).status_code == 403
        assert request("/owner/usage/credits/company-a", role).status_code == 403
    summary = request("/owner/usage/credits", Role.PRODUCT_OWNER)
    assert summary.status_code == 200
    assert summary.headers["cache-control"] == "no-store"
    assert [(row["company_name"], row["credits_used"]) for row in summary.json()] == [
        ("Acme", 7), ("Bravo", 3),
    ]
    detail = request("/owner/usage/credits/company-a", Role.PRODUCT_OWNER)
    assert detail.status_code == 200
    assert detail.json()["credits_used"] == 7
    assert detail.json()["operations"] == 1
    assert detail.json()["employees"] == [{
        "employee_id": "employee-a", "employee_name": "Alice", "credits_used": 7,
        "operations": 1, "model_usage": [{"provider": "groq", "model_name": "model-a",
                                   "calls": 1, "input_tokens": 0, "output_tokens": 0}],
    }]
    assert request("/owner/usage/credits/company-missing", Role.PRODUCT_OWNER).status_code == 404
    assert request("/owner/usage/credits/company-a?date_from=2026-12-13", Role.PRODUCT_OWNER).json()["credits_used"] == 0
