"""Tests for token-based identity resolution."""

import asyncio
from pathlib import Path
import shutil

import httpx
import pytest
from fastapi import HTTPException

from app.auth import Identity, get_identity
from mock_server.main import app as mock_app
import mock_server.main as mock_server
from app.connectors.mock import MockCreditConnector


@pytest.fixture(autouse=True)
def isolated_mock_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for filename in ("companies.json", "employee_credits.json"):
        shutil.copy(source / filename, tmp_path / filename)
    monkeypatch.setattr(mock_server, "MockCreditConnector", lambda: MockCreditConnector(tmp_path))


def resolve_identity(token: str | None) -> Identity:
    async def resolve() -> Identity:
        transport = httpx.ASGITransport(app=mock_app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mock-backend",
        ) as client:
            return await get_identity(token, client=client)

    return asyncio.run(resolve())


def test_employee_token() -> None:
    identity = resolve_identity("employee")

    assert identity == Identity(
        user_id="employee-a1",
        company_id="company-a",
        role="employee",
        display_name="Employee A One",
    )


def test_credit_manager_token() -> None:
    identity = resolve_identity("credit-manager")

    assert identity == Identity(
        user_id="manager-a",
        company_id="company-a",
        role="credit_manager",
        display_name="Manager A",
    )


def test_credit_manager_can_select_registered_mock_company(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for filename in ("companies.json", "employee_credits.json"):
        shutil.copy(source / filename, tmp_path / filename)
    connector = MockCreditConnector(tmp_path)
    monkeypatch.setattr(mock_server, "MockCreditConnector", lambda: connector)
    new_company = connector.register_company("New client")

    assert resolve_identity("credit-manager:company-b") == Identity(
        user_id="manager-b", company_id="company-b", role="credit_manager",
        display_name="Manager B",
    )
    assert resolve_identity(f"credit-manager:{new_company['id']}") == Identity(
        user_id=f"dev-manager-{new_company['id']}",
        company_id=new_company["id"],
        role="credit_manager",
    )
    with pytest.raises(HTTPException) as error:
        resolve_identity("credit-manager:missing")
    assert error.value.status_code == 401


def test_new_employee_can_use_mock_development_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for filename in ("companies.json", "employee_credits.json"):
        shutil.copy(source / filename, tmp_path / filename)
    connector = MockCreditConnector(tmp_path)
    monkeypatch.setattr(mock_server, "MockCreditConnector", lambda: connector)
    company = connector.register_company("New client")
    employee = connector.register_employee(company["id"], "New Colleague")

    assert resolve_identity(f"employee:{employee['id']}") == Identity(
        user_id=employee["id"], company_id=company["id"], role="employee",
        display_name="New Colleague",
    )
    with pytest.raises(HTTPException) as error:
        resolve_identity("employee:missing")
    assert error.value.status_code == 401


def test_deactivated_employee_can_sign_in_for_non_ai_features(tmp_path: Path) -> None:
    connector = MockCreditConnector(tmp_path)
    company = connector.register_company("Test company")
    employee = connector.register_employee(company["id"], "Former employee")
    connector.deactivate_employee(company["id"], employee["id"])
    assert resolve_identity(f"employee:{employee['id']}").user_id == employee["id"]


def test_deactivated_company_can_sign_in_for_non_ai_features(tmp_path: Path) -> None:
    connector = MockCreditConnector(tmp_path)
    connector.deactivate_company("company-a", "product-owner")
    for token in ("credit-manager", "employee", "credit-manager:company-a", "employee:employee-a1"):
        assert resolve_identity(token).company_id == "company-a"
    assert resolve_identity("product-owner").role.value == "product_owner"


def test_product_owner_token() -> None:
    identity = resolve_identity("product-owner")

    assert identity == Identity(
        user_id="product-owner",
        company_id="platform",
        role="product_owner",
        display_name="Product Owner",
    )


def test_bad_token_is_refused() -> None:
    with pytest.raises(HTTPException) as error:
        resolve_identity("not-a-real-token")

    assert error.value.status_code == 401
    assert error.value.detail == "Authentication token is invalid"


def test_expired_token_is_refused_with_clear_message() -> None:
    with pytest.raises(HTTPException) as error:
        resolve_identity("expired")

    assert error.value.status_code == 401
    assert error.value.detail == "Authentication token has expired"


def test_missing_token_is_refused() -> None:
    with pytest.raises(HTTPException) as error:
        resolve_identity(None)

    assert error.value.status_code == 401
    assert error.value.detail == "Authentication token is required"
