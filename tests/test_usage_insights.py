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
