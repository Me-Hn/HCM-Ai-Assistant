"""Tests for identity, company registration, employee listing, and CORS."""

import asyncio
from pathlib import Path
import shutil
from typing import Any

import httpx
import pytest
from fastapi import Request

import app.api.company as company_api
import app.audit.middleware as audit_middleware
import app.credits.rules as credit_rules
from app.auth import Identity, Role, get_current_user
from app.config import get_settings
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
def company_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> MockCreditConnector:
    for filename in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(PROJECT_ROOT / "mock_data" / filename, tmp_path / filename)
    (tmp_path / "credit_ledger.jsonl").touch()
    connector = MockCreditConnector(tmp_path)

    async def ignore_audit(**_: Any) -> None:
        return None

    monkeypatch.setattr(company_api, "get_credit_connector", lambda: connector)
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
    ("GET", "/me", None, set(Role)),
    ("GET", "/dev/companies", None, {Role.CREDIT_MANAGER}),
    ("GET", "/dev/employees", None, {Role.CREDIT_MANAGER}),
    ("POST", "/admin/companies", {"name": "New Company"}, {Role.PRODUCT_OWNER}),
    ("POST", "/company/employees", {"name": "New Employee"}, {Role.CREDIT_MANAGER}),
    (
        "GET",
        "/company/employees",
        None,
        {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER},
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
    company_store: MockCreditConnector,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    allowed_roles: set[Role],
    role: Role,
) -> None:
    del company_store

    response = request_api(USERS[role], method, path, json=body)

    expected_status = 200 if role in allowed_roles else 403
    assert response.status_code == expected_status, response.text


def test_me_returns_only_verified_identity(
    company_store: MockCreditConnector,
) -> None:
    del company_store

    response = request_api(USERS[Role.EMPLOYEE], "GET", "/me")

    assert response.status_code == 200
    assert response.json() == {
        "user_id": "employee-a1",
        "company_id": "company-a",
        "role": "employee",
    }


def test_product_owner_registers_valid_company(
    company_store: MockCreditConnector,
) -> None:
    response = request_api(
        USERS[Role.PRODUCT_OWNER],
        "POST",
        "/admin/companies",
        json={"name": "  Example Company  "},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Example Company"
    assert response.json()["credit_pool"] == 0
    assert company_store.get_company(response.json()["id"]) == response.json()


@pytest.mark.parametrize("name", ["", "   ", 123, None])
def test_company_name_is_validated(
    company_store: MockCreditConnector,
    name: Any,
) -> None:
    del company_store

    response = request_api(
        USERS[Role.PRODUCT_OWNER],
        "POST",
        "/admin/companies",
        json={"name": name},
    )

    assert response.status_code == 422


def test_manager_sees_only_own_company_employees(
    company_store: MockCreditConnector,
) -> None:
    del company_store

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "GET",
        "/company/employees",
        params={"company_id": "company-b"},
    )

    assert response.status_code == 200
    assert {employee["id"] for employee in response.json()} == {
        "manager-a",
        "employee-a1",
        "employee-a2",
    }
    assert all(
        set(employee) == {"id", "name", "role", "credit_balance"}
        for employee in response.json()
    )


def test_development_employee_choices_include_registered_employee(
    company_store: MockCreditConnector,
) -> None:
    company = company_store.register_company("New Company")
    employee = company_store.register_employee(company["id"], "New Colleague")

    response = request_api(USERS[Role.CREDIT_MANAGER], "GET", "/dev/employees")

    assert response.status_code == 200
    assert {"id": employee["id"], "name": "New Colleague", "company_id": company["id"]} in response.json()
    assert all(set(item) == {"id", "name", "company_id"} for item in response.json())


def test_manager_registers_employee_for_own_company(
    company_store: MockCreditConnector,
) -> None:
    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/company/employees",
        json={"name": "  New Colleague  ", "company_id": "company-b"},
    )
    assert response.status_code == 422  # Company selection is never client-controlled.

    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/company/employees",
        json={"name": "  New Colleague  "},
    )
    assert response.status_code == 200
    employee = response.json()
    assert employee == {
        "id": employee["id"], "name": "New Colleague",
        "role": "employee", "credit_balance": 0,
    }
    assert company_store.get_employee_balance(employee["id"])["company_id"] == "company-a"
    assert employee in request_api(
        USERS[Role.CREDIT_MANAGER], "GET", "/company/employees"
    ).json()
    assert employee["id"] not in {
        person["id"] for person in company_store.list_company_employees("company-b")
    }


@pytest.mark.parametrize("name", ["", "   ", 123, None, "x" * 201])
def test_employee_name_is_validated(
    company_store: MockCreditConnector, name: Any,
) -> None:
    response = request_api(
        USERS[Role.CREDIT_MANAGER], "POST", "/company/employees", json={"name": name}
    )
    assert response.status_code == 422
    assert len(company_store.list_company_employees("company-a")) == 3


def test_registered_employee_can_receive_company_credits(
    company_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ignore_audit(**_: Any) -> None:
        return None

    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: company_store)
    monkeypatch.setattr(credit_rules, "log_event", ignore_audit)
    company_store.save_company_pool("company-a", 10)
    created = request_api(
        USERS[Role.CREDIT_MANAGER], "POST", "/company/employees", json={"name": "New Colleague"}
    )
    assert created.status_code == 200
    employee_id = created.json()["id"]

    assigned = request_api(
        USERS[Role.CREDIT_MANAGER], "POST", "/credits/assign",
        json={"employee_id": employee_id, "amount": 4},
    )
    assert assigned.status_code == 200
    assert company_store.get_employee_balance(employee_id)["balance"] == 4
    assert company_store.get_company("company-a")["credit_pool"] == 6


def test_new_company_can_register_employee_and_assign_credits(
    company_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ignore_audit(**_: Any) -> None:
        return None

    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: company_store)
    monkeypatch.setattr(credit_rules, "log_event", ignore_audit)
    created_company = request_api(
        USERS[Role.PRODUCT_OWNER], "POST", "/admin/companies", json={"name": "New Company"}
    )
    assert created_company.status_code == 200
    company_id = created_company.json()["id"]
    manager = Identity(user_id="dev-manager", company_id=company_id, role=Role.CREDIT_MANAGER)
    assert request_api(manager, "GET", "/company/employees").json() == []

    given = request_api(
        USERS[Role.PRODUCT_OWNER], "POST",
        f"/admin/companies/{company_id}/credits", json={"amount": 5},
    )
    assert given.status_code == 200
    registered = request_api(
        manager, "POST", "/company/employees", json={"name": "First Employee"}
    )
    assert registered.status_code == 200
    employee_id = registered.json()["id"]
    assert request_api(manager, "GET", "/company/employees").json() == [registered.json()]

    assigned = request_api(
        manager, "POST", "/credits/assign",
        json={"employee_id": employee_id, "amount": 3},
    )
    assert assigned.status_code == 200
    assert company_store.get_company(company_id)["credit_pool"] == 2
    assert company_store.get_employee_balance(employee_id)["balance"] == 3
    assert company_store.get_employee_balance(employee_id)["company_id"] == company_id


def test_register_employee_requires_existing_company(
    company_store: MockCreditConnector,
) -> None:
    response = request_api(
        Identity(user_id="manager-missing", company_id="missing", role=Role.CREDIT_MANAGER),
        "POST", "/company/employees", json={"name": "First Employee"},
    )
    assert response.status_code == 404
    assert company_store.get_employee_balance("manager-missing") is None


@pytest.mark.parametrize(
    ("user", "method", "path", "body"),
    [
        (USERS[Role.EMPLOYEE], "GET", "/me", None),
        (
            USERS[Role.PRODUCT_OWNER],
            "POST",
            "/admin/companies",
            {"name": "Token Safety Company"},
        ),
        (USERS[Role.CREDIT_MANAGER], "GET", "/company/employees", None),
    ],
)
def test_token_never_appears_in_responses(
    company_store: MockCreditConnector,
    user: Identity,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    del company_store
    token = "response-must-not-contain-this-token"

    response = request_api(
        user,
        method,
        path,
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert token not in response.text
    assert token not in str(response.headers)


def test_cors_allows_only_configured_origin(
    company_store: MockCreditConnector,
) -> None:
    del company_store
    allowed_origin = str(get_settings().dashboard_origin).rstrip("/")
    preflight_headers = {
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "Authorization",
    }

    allowed = request_api(
        USERS[Role.EMPLOYEE],
        "OPTIONS",
        "/me",
        headers={"Origin": allowed_origin, **preflight_headers},
    )
    denied = request_api(
        USERS[Role.EMPLOYEE],
        "OPTIONS",
        "/me",
        headers={"Origin": "https://not-allowed.example", **preflight_headers},
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == allowed_origin
    assert allowed.headers["access-control-allow-origin"] != "*"
    assert "access-control-allow-origin" not in denied.headers
