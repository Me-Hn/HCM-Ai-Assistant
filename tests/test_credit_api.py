"""Tests for credit API authorization, validation, and filtering."""

import asyncio
import json
from pathlib import Path
import shutil
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import Request

import app.audit.middleware as audit_middleware
import app.credits.rules as credit_rules
from app.auth import Identity, Role, get_current_user
from app.connectors.base import LedgerEntry
from app.connectors.mock import MockCreditConnector
from app.main import app


PROJECT_ROOT = Path(__file__).resolve().parents[1]
USERS = {
    Role.EMPLOYEE: Identity(
        user_id="employee-a1",
        company_id="company-a",
        role=Role.EMPLOYEE,
    ),
    Role.CREDIT_MANAGER: Identity(
        user_id="manager-a",
        company_id="company-a",
        role=Role.CREDIT_MANAGER,
    ),
    Role.PRODUCT_OWNER: Identity(
        user_id="product-owner",
        company_id="platform",
        role=Role.PRODUCT_OWNER,
    ),
    Role.MANAGER: Identity(user_id="manager-leave-a", company_id="company-a", role=Role.MANAGER),
    Role.HR: Identity(user_id="hr-a", company_id="company-a", role=Role.HR),
}


@pytest.fixture
def api_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> MockCreditConnector:
    for filename in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(PROJECT_ROOT / "mock_data" / filename, tmp_path / filename)
    employee_path = tmp_path / "employee_credits.json"
    employees = json.loads(employee_path.read_text())
    for employee in employees:
        if employee["user_id"] in {"employee-a1", "employee-a2"}:
            employee["active"] = True
            employee.pop("deactivated_at", None)
            employee.pop("reclaimed_credits", None)
    employee_path.write_text(json.dumps(employees))
    (tmp_path / "credit_ledger.jsonl").touch()

    connector = MockCreditConnector(tmp_path)
    connector.save_company_pool("company-a", 100)
    for entry in _seed_ledger_entries():
        connector.append_ledger_entry(entry)

    async def ignore_audit(**_: Any) -> None:
        return None

    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: connector)
    monkeypatch.setattr(credit_rules, "log_event", ignore_audit)
    monkeypatch.setattr(audit_middleware, "log_event", ignore_audit)
    return connector


def request_api(
    user: Identity,
    method: str,
    path: str,
    *,
    json: Any = None,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    async def request() -> httpx.Response:
        async def override_current_user(request: Request) -> Identity:
            request.state.identity = user
            return user

        app.dependency_overrides[get_current_user] = override_current_user
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://app",
            ) as client:
                return await client.request(
                    method,
                    path,
                    json=json,
                    params=params,
                    headers=headers,
                )
        finally:
            app.dependency_overrides.clear()

    return asyncio.run(request())


ROUTE_CASES = [
    (
        "POST",
        "/admin/companies/company-a/credits",
        {"amount": 1},
        {Role.PRODUCT_OWNER},
    ),
    (
        "POST",
        "/credits/assign",
        {"employee_id": "employee-a2", "amount": 1},
        {Role.CREDIT_MANAGER},
    ),
    (
        "GET",
        "/credits/me",
        None,
        {Role.EMPLOYEE, Role.CREDIT_MANAGER, Role.PRODUCT_OWNER},
    ),
    (
        "GET",
        "/credits/pool",
        None,
        {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER},
    ),
    (
        "GET",
        "/credits/ledger",
        None,
        {Role.PRODUCT_OWNER},
    ),
    (
        "GET",
        "/admin/companies",
        None,
        {Role.PRODUCT_OWNER},
    ),
    (
        "GET",
        "/credits/prices",
        None,
        {Role.EMPLOYEE, Role.CREDIT_MANAGER, Role.PRODUCT_OWNER},
    ),
]


@pytest.mark.parametrize(
    ("method", "path", "body", "allowed_roles", "role"),
    [
        (*route_case, role)
        for route_case in ROUTE_CASES
        for role in Role
    ],
)
def test_each_route_enforces_each_role(
    api_store: MockCreditConnector,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    allowed_roles: set[Role],
    role: Role,
) -> None:
    del api_store

    response = request_api(USERS[role], method, path, json=body)

    expected_status = 200 if role in allowed_roles else 403
    assert response.status_code == expected_status, response.text


def test_credit_manager_cannot_assign_to_company_b(
    api_store: MockCreditConnector,
) -> None:
    other = api_store.register_employee("company-b", "Cross-company colleague")
    company_before = api_store.get_company("company-b")
    employee_before = api_store.get_employee_balance(other["id"])

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/credits/assign",
        json={"employee_id": other["id"], "amount": 1},
    )

    assert response.status_code == 403
    assert api_store.get_company("company-b") == company_before
    assert api_store.get_employee_balance(other["id"]) == employee_before


def test_credit_manager_pool_ignores_company_selector(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "GET",
        "/credits/pool",
        params={"company_id": "company-b"},
    )

    assert response.status_code == 200
    assert [company["id"] for company in response.json()] == ["company-a"]


def test_credit_manager_ledger_is_forbidden(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "GET",
        "/credits/ledger",
    )

    assert response.status_code == 403
    assert "company_id" not in response.text


def test_employee_ledger_is_forbidden_even_with_requested_user_id(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.EMPLOYEE],
        "GET",
        "/credits/ledger",
        params={"user_id": "employee-a2"},
    )

    assert response.status_code == 403
    assert "employee-a2" not in response.text


def test_own_balance_ignores_user_id_in_body_and_query(
    api_store: MockCreditConnector,
) -> None:

    response = request_api(
        USERS[Role.EMPLOYEE],
        "GET",
        "/credits/me",
        json={"user_id": "employee-b1"},
        params={"user_id": "employee-a2"},
    )

    assert response.status_code == 200
    assert response.json() == {"balance": api_store.get_employee_balance("employee-a1")["balance"]}


def test_manager_balance_payload_contains_only_own_balance(api_store: MockCreditConnector) -> None:
    response = request_api(USERS[Role.CREDIT_MANAGER], "GET", "/credits/me",
                           params={"user_id": "employee-a1", "company_id": "company-b"})
    assert response.status_code == 200
    assert response.json() == {"balance": api_store.get_employee_balance("manager-a")["balance"]}
    assert response.headers["cache-control"] == "no-store"


def test_manager_allocation_response_contains_no_ledger_details(api_store: MockCreditConnector) -> None:
    response = request_api(USERS[Role.CREDIT_MANAGER], "POST", "/credits/assign",
                           json={"employee_id": "employee-a2", "amount": 1})
    assert response.status_code == 200
    assert response.json() == {"status": "assigned"}


def test_owner_can_filter_credit_history_by_company_and_user(api_store: MockCreditConnector) -> None:
    response = request_api(USERS[Role.PRODUCT_OWNER], "GET", "/credits/ledger",
                           params={"company_id": "company-a", "user_id": "employee-a1"})
    assert response.status_code == 200
    assert response.json()
    assert all(row["company_id"] == "company-a" and row["user_id"] == "employee-a1"
               for row in response.json())


@pytest.mark.parametrize("bad_amount", [0, -1, 1.5, True, "2"])
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/admin/companies/company-a/credits", {}),
        ("/credits/assign", {"employee_id": "employee-a2"}),
    ],
)
def test_bad_amounts_return_422(
    api_store: MockCreditConnector,
    path: str,
    body: dict[str, Any],
    bad_amount: Any,
) -> None:
    del api_store
    actor = (
        USERS[Role.PRODUCT_OWNER]
        if path.startswith("/admin")
        else USERS[Role.CREDIT_MANAGER]
    )

    response = request_api(
        actor,
        "POST",
        path,
        json={**body, "amount": bad_amount},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("employee_id", ["", "   ", 123])
def test_bad_employee_ids_return_422(
    api_store: MockCreditConnector,
    employee_id: Any,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/credits/assign",
        json={"employee_id": employee_id, "amount": 1},
    )

    assert response.status_code == 422


def test_blank_company_id_returns_422(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.PRODUCT_OWNER],
        "POST",
        "/admin/companies/%20%20/credits",
        json={"amount": 1},
    )

    assert response.status_code == 422


def test_missing_company_and_employee_return_404(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    missing_company = request_api(
        USERS[Role.PRODUCT_OWNER],
        "POST",
        "/admin/companies/missing/credits",
        json={"amount": 1},
    )
    missing_employee = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/credits/assign",
        json={"employee_id": "missing", "amount": 1},
    )

    assert missing_company.status_code == 404
    assert missing_employee.status_code == 404
    assert "/" not in missing_company.json()["detail"]
    assert "/" not in missing_employee.json()["detail"]


def test_insufficient_company_pool_returns_409(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/credits/assign",
        json={"employee_id": "employee-a2", "amount": 101},
    )

    assert response.status_code == 409
    assert "enough credits" in response.json()["detail"]


def test_retry_key_prevents_duplicate_company_allocation_and_distribution(
    api_store: MockCreditConnector,
) -> None:
    allocation_key = str(uuid4())
    assignment_key = str(uuid4())
    owner = USERS[Role.PRODUCT_OWNER]
    manager = USERS[Role.CREDIT_MANAGER]

    first = request_api(owner, "POST", "/admin/companies/company-a/credits",
                        json={"amount": 5}, headers={"Idempotency-Key": allocation_key})
    retry = request_api(owner, "POST", "/admin/companies/company-a/credits",
                        json={"amount": 5}, headers={"Idempotency-Key": allocation_key})
    assert first.status_code == retry.status_code == 200
    assert first.json() == retry.json()
    assert api_store.get_company("company-a")["credit_pool"] == 105

    first = request_api(manager, "POST", "/credits/assign",
                        json={"employee_id": "employee-a2", "amount": 3},
                        headers={"Idempotency-Key": assignment_key})
    retry = request_api(manager, "POST", "/credits/assign",
                        json={"employee_id": "employee-a2", "amount": 3},
                        headers={"Idempotency-Key": assignment_key})
    assert first.status_code == retry.status_code == 200
    assert first.json() == retry.json()
    assert api_store.get_company("company-a")["credit_pool"] == 102
    assert api_store.get_employee_balance("employee-a2")["balance"] == 3

    conflict = request_api(manager, "POST", "/credits/assign",
                           json={"employee_id": "employee-a2", "amount": 4},
                           headers={"Idempotency-Key": assignment_key})
    assert conflict.status_code == 422
    assert api_store.get_employee_balance("employee-a2")["balance"] == 3


def test_invalid_retry_key_does_not_allocate(
    api_store: MockCreditConnector,
) -> None:
    before = api_store.get_company("company-a")
    response = request_api(
        USERS[Role.PRODUCT_OWNER], "POST", "/admin/companies/company-a/credits",
        json={"amount": 5}, headers={"Idempotency-Key": "not-a-uuid"},
    )
    assert response.status_code == 422
    assert api_store.get_company("company-a") == before


def test_identity_fields_are_rejected_from_mutation_body(
    api_store: MockCreditConnector,
) -> None:
    del api_store

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/credits/assign",
        json={
            "employee_id": "employee-a2",
            "amount": 1,
            "company_id": "company-b",
            "role": "product_owner",
            "user_id": "manager-b",
        },
    )

    assert response.status_code == 422


@pytest.mark.parametrize("path", ["/credits/charge", "/credits/refund"])
def test_charge_and_refund_routes_do_not_exist(
    api_store: MockCreditConnector,
    path: str,
) -> None:
    del api_store

    response = request_api(USERS[Role.PRODUCT_OWNER], "POST", path, json={})

    assert response.status_code == 404


def _seed_ledger_entries() -> list[LedgerEntry]:
    return [
        {
            "id": "ledger-a1",
            "time": "2026-01-01T00:00:00+00:00",
            "type": "charged",
            "company_id": "company-a",
            "user_id": "employee-a1",
            "amount": 1,
            "balance_after": 9,
            "request_id": "00000000-0000-0000-0000-000000000001",
        },
        {
            "id": "ledger-a2",
            "time": "2026-01-01T00:01:00+00:00",
            "type": "assigned",
            "company_id": "company-a",
            "user_id": "employee-a2",
            "amount": 2,
            "balance_after": 2,
            "request_id": "00000000-0000-0000-0000-000000000002",
        },
        {
            "id": "ledger-b1",
            "time": "2026-01-01T00:02:00+00:00",
            "type": "charged",
            "company_id": "company-b",
            "user_id": "employee-b1",
            "amount": 1,
            "balance_after": 9,
            "request_id": "00000000-0000-0000-0000-000000000003",
        },
    ]
