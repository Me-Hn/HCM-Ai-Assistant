"""Access boundaries and aggregation rules for usage insights."""

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from contextlib import nullcontext
from uuid import uuid4

import httpx
import psycopg
from fastapi import Request

from app.auth import Identity, Role, get_current_user
from app.main import app
from app.api import usage_insights as api
from app.usage.insights import low_credit_level, tokens
from app.usage.insights import notify_once
from app.config import get_settings


class Connector:
    def transaction(self):
        return nullcontext()

    def list_companies(self):
        return [{"id": "a", "name": "Acme", "credit_pool": 2},
                {"id": "b", "name": "Bravo", "credit_pool": 80}]

    def list_company_employees(self, company_id):
        return {"a": [{"id": "a1", "name": "Alice", "role": "employee", "credit_balance": 1}],
                "b": [{"id": "b1", "name": "Bob", "role": "employee", "credit_balance": 10}]}[company_id]

    def get_ledger_entries(self):
        return [
            {"id": "given-a", "time": "2026-12-01", "type": "given", "company_id": "a",
             "user_id": "owner", "amount": 100, "request_id": "g1"},
            {"id": "given-b", "time": "2026-12-01", "type": "given", "company_id": "b",
             "user_id": "owner", "amount": 100, "request_id": "g2"},
            {"id": "assigned-a", "time": "2026-12-01", "type": "assigned", "company_id": "a",
             "user_id": "a1", "amount": 20, "request_id": "a1"},
            {"id": "charged-a", "time": "2026-12-12", "type": "charged", "company_id": "a",
             "user_id": "a1", "amount": 5, "request_id": "c1"},
        ]


def request(path: str, identity: Identity) -> httpx.Response:
    async def run():
        async def current_user(req: Request):
            req.state.identity = identity
            return identity
        app.dependency_overrides[get_current_user] = current_user
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://test") as client:
                return await client.get(path)
        finally:
            app.dependency_overrides.clear()
    return asyncio.run(run())


def test_company_scope_and_hidden_provider_fields(monkeypatch):
    monkeypatch.setattr(api, "credit_snapshot", lambda: (Connector().list_companies(),
                         {cid: Connector().list_company_employees(cid) for cid in ("a", "b")},
                         Connector().get_ledger_entries()))
    monkeypatch.setattr(api, "thresholds", lambda: asyncio.sleep(0, result=(Decimal(20), Decimal(5))))
    monkeypatch.setattr(api, "notify_once", lambda *args: asyncio.sleep(0))
    monkeypatch.setattr(api, "call_rows", lambda *args: asyncio.sleep(0, result=[]))
    manager = Identity(user_id="manager-a", company_id="a", role=Role.CREDIT_MANAGER)
    owner = Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER)
    assert request("/usage/admin/summary", manager).status_code == 403
    assert request("/usage/company/credits", owner).status_code == 403
    response = request("/usage/company/credits?date_from=2026-12-01&date_to=2026-12-14", manager)
    assert response.status_code == 200
    assert response.json()["credits_left"] == 3
    assert response.json()["level"] == "critical"
    assert "provider" not in response.text and "tokens" not in response.text
    response = request("/usage/company/employees?date_from=2026-12-01&date_to=2026-12-14", manager)
    assert [row["employee_id"] for row in response.json()] == ["a1"]
    assert "Bob" not in response.text and "provider" not in response.text
    assert request("/usage/company/credits?company=b", manager).json()["credits_left"] == 3


def test_credit_overview_scopes_company_and_employee_data(monkeypatch):
    monkeypatch.setattr(api, "credit_snapshot", lambda: (Connector().list_companies(),
                         {cid: Connector().list_company_employees(cid) for cid in ("a", "b")},
                         Connector().get_ledger_entries()))
    monkeypatch.setattr(api, "thresholds", lambda: asyncio.sleep(0, result=(Decimal(20), Decimal(5))))
    employee = Identity(user_id="a1", company_id="a", role=Role.EMPLOYEE)
    manager = Identity(user_id="manager-a", company_id="a", role=Role.CREDIT_MANAGER)
    owner = Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER)

    own = request("/usage/overview?company_id=b", employee)
    assert own.status_code == 200
    assert own.json()["employee"]["credits_used"] == 5
    assert "Bravo" not in own.text and "Bob" not in own.text
    assert own.headers["cache-control"] == "no-store"

    company = request("/usage/overview?company_id=b", manager)
    assert company.status_code == 200
    assert company.json()["company"]["credits_left"] == 3
    assert [row["name"] for row in company.json()["employees"]] == ["Alice"]
    assert "Bravo" not in company.text and "Bob" not in company.text

    all_companies = request("/usage/overview", owner)
    assert [row["name"] for row in all_companies.json()["companies"]] == ["Acme", "Bravo"]
    assert all_companies.json()["employees"] == []
    selected = request("/usage/overview?company_id=b", owner)
    assert [row["name"] for row in selected.json()["employees"]] == ["Bob"]
    assert request("/usage/overview?company_id=missing", owner).status_code == 404


def test_my_credit_summary_uses_scoped_balances_and_net_ledger_usage(monkeypatch):
    connector = Connector()
    entries = connector.get_ledger_entries()
    entries[-1] = {**entries[-1], "time": date.today().isoformat()}
    entries.extend([
        {"id": "charged-b", "time": date.today().isoformat(), "type": "charged",
         "company_id": "b", "user_id": "b1", "amount": 3, "request_id": "c2"},
        {"id": "refunded-b", "time": date.today().isoformat(), "type": "refunded",
         "company_id": "b", "user_id": "b1", "amount": 3, "charge_id": "charged-b", "request_id": "r2"},
    ])
    monkeypatch.setattr(api, "credit_snapshot", lambda: (
        connector.list_companies(),
        {cid: connector.list_company_employees(cid) for cid in ("a", "b")}, entries,
    ))
    employee = request("/usage/credit-summary", Identity(user_id="a1", company_id="a", role=Role.EMPLOYEE))
    assert employee.json()["available"] == 1
    assert employee.json()["employee_available"] == 0
    assert employee.json()["recorded_allocations"] == 20
    assert employee.json()["assigned"] == 6
    assert employee.json()["consumed"] == 5
    assert employee.json()["daily"][-1]["credits_used"] == 5
    assert "b1" not in employee.text and "credit_pool" not in employee.text
    manager = request("/usage/credit-summary", Identity(user_id="manager-a", company_id="a", role=Role.CREDIT_MANAGER))
    assert manager.json()["available"] == 2
    assert manager.json()["employee_available"] == 1
    assert manager.json()["assigned"] == 8
    assert manager.json()["recorded_allocations"] == 100
    assert manager.json()["consumed"] == 5
    owner = request("/usage/credit-summary", Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER))
    assert owner.json()["available"] == 82
    assert owner.json()["employee_available"] == 11
    assert owner.json()["assigned"] == 98
    assert owner.json()["recorded_allocations"] == 200
    assert owner.json()["consumed"] == 5
    assert owner.headers["cache-control"] == "no-store"
    selected = request("/usage/credit-summary?company_id=b", Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER))
    assert selected.json()["available"] == 80
    assert selected.json()["employee_available"] == 10
    assert selected.json()["consumed"] == 0
    assert selected.json()["scope_company_id"] == "b"
    assert selected.json()["daily"][-1]["credits_used"] == 0
    assert request("/usage/credit-summary?company_id=b", Identity(user_id="manager-a", company_id="a", role=Role.CREDIT_MANAGER)).status_code == 403
    assert request("/usage/credit-summary?company_id=missing", Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER)).status_code == 404


def test_threshold_boundaries():
    assert low_credit_level(21, 100, Decimal(20), Decimal(5)) is None
    assert low_credit_level(20, 100, Decimal(20), Decimal(5)) == "warning"
    assert low_credit_level(5, 100, Decimal(20), Decimal(5)) == "critical"
    assert low_credit_level(0, 100, Decimal(20), Decimal(5)) == "empty"


def test_missing_tokens_are_excluded_from_totals(monkeypatch):
    stamp = datetime(2026, 12, 12, tzinfo=timezone.utc)
    rows = [{"request_id": "one", "company_id": "a", "created_at": stamp,
             "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "success": True},
            {"request_id": "two", "company_id": "b", "created_at": stamp,
             "input_tokens": None, "output_tokens": None, "total_tokens": None, "success": False}]
    async def calls(*args):
        return rows
    monkeypatch.setattr(api, "call_rows", calls)
    monkeypatch.setattr(api, "credit_snapshot", lambda: (Connector().list_companies(), {}, []))
    owner = Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER)
    summary = request("/usage/admin/summary?date_from=2026-12-12&date_to=2026-12-12", owner)
    assert summary.status_code == 200
    assert summary.json()["calls"] == 2
    assert summary.json()["total_tokens"] == 15
    assert summary.json()["missing_token_calls"] == 1
    assert tokens(rows[1]) is None


def test_admin_sees_all_companies(monkeypatch):
    async def calls(*args):
        return [{"company_id": "a"}, {"company_id": "b"}]
    monkeypatch.setattr(api, "call_rows", calls)
    monkeypatch.setattr(api, "credit_snapshot", lambda: (Connector().list_companies(), {}, []))
    owner = Identity(user_id="owner", company_id="platform", role=Role.PRODUCT_OWNER)
    response = request("/usage/admin/top-companies", owner)
    assert response.status_code == 200
    assert {row["company_id"] for row in response.json()} == {"a", "b"}


def test_notifications_once_per_level_and_reset_after_credit_addition():
    company_id = f"insights-test-{uuid4()}"
    assert asyncio.run(notify_once(company_id, None, "warning", "first-allocation")) is True
    assert asyncio.run(notify_once(company_id, None, "warning", "first-allocation")) is False
    assert asyncio.run(notify_once(company_id, None, "critical", "first-allocation")) is True
    assert asyncio.run(notify_once(company_id, None, "warning", "second-allocation")) is True
    with psycopg.connect(get_settings().database_url) as connection:
        rows = connection.execute(
            "SELECT level, credit_cycle FROM low_credit_notifications WHERE company_id = %s",
            (company_id,),
        ).fetchall()
    assert sorted(rows) == [("critical", "first-allocation"),
                            ("warning", "first-allocation"),
                            ("warning", "second-allocation")]
