"""Tests for role, action, and company permission checks."""

import asyncio

import httpx
import pytest
from fastapi import HTTPException, Request

from app.auth import Action, Identity, Role, can, get_current_user, require, same_company
from app.main import app


def make_user(role: Role, company_id: str = "company-a") -> Identity:
    return Identity(user_id=f"user-{role.value}", company_id=company_id, role=role)


def check_dependency(user: Identity, action: Action) -> Identity:
    return asyncio.run(require(action)(user))


def assert_forbidden(user: Identity, action: Action) -> None:
    with pytest.raises(HTTPException) as error:
        check_dependency(user, action)

    assert error.value.status_code == 403
    assert action.value in error.value.detail


def assert_permissions(user: Identity, allowed_actions: set[Action]) -> None:
    for action in Action:
        if action in allowed_actions:
            assert can(user, action)
            assert check_dependency(user, action) == user
        else:
            assert not can(user, action)
            assert_forbidden(user, action)


def test_employee_allowed_and_forbidden_actions() -> None:
    user = make_user(Role.EMPLOYEE)

    assert_permissions(
        user,
        {
            Action.ASK_POLICY_QUESTION,
            Action.VIEW_OWN_DATA,
            Action.VIEW_CREDIT_PRICES,
            Action.SEARCH_POLICIES,
            Action.READ_POLICY_DOCUMENT,
            Action.EXPORT_DATA,
        },
    )


def test_credit_manager_allowed_and_forbidden_actions() -> None:
    user = make_user(Role.CREDIT_MANAGER)

    assert_permissions(
        user,
        {
            Action.ASK_POLICY_QUESTION,
            Action.VIEW_OWN_DATA,
            Action.ASSIGN_CREDITS,
            Action.RETURN_EMPLOYEE_CREDITS,
            Action.REGISTER_EMPLOYEE,
            Action.DEACTIVATE_EMPLOYEE,
            Action.ACTIVATE_EMPLOYEE,
            Action.VIEW_CREDIT_POOL,
            Action.VIEW_CREDIT_PRICES,
            Action.MANAGE_POLICIES,
            Action.SEARCH_POLICIES,
            Action.READ_POLICY_DOCUMENT,
            Action.BROWSE_POLICY_LIBRARY,
            Action.VIEW_COMPANY_EMPLOYEES,
            Action.VIEW_COMPANY_USAGE,
            Action.EXPORT_DATA,
        },
    )


def test_product_owner_allowed_and_forbidden_actions() -> None:
    user = make_user(Role.PRODUCT_OWNER)

    assert_permissions(
        user,
        {
            Action.ASK_POLICY_QUESTION,
            Action.VIEW_OWN_DATA,
            Action.REGISTER_COMPANY,
            Action.DEACTIVATE_COMPANY,
            Action.ACTIVATE_COMPANY,
            Action.GIVE_COMPANY_CREDITS,
            Action.RETURN_COMPANY_CREDITS,
            Action.VIEW_CREDIT_POOL,
            Action.VIEW_CREDIT_LEDGER,
            Action.VIEW_COMPANIES,
            Action.VIEW_CREDIT_PRICES,
            Action.MANAGE_POLICIES,
            Action.SEARCH_POLICIES,
            Action.READ_POLICY_DOCUMENT,
            Action.BROWSE_POLICY_LIBRARY,
            Action.VIEW_COMPANY_EMPLOYEES,
            Action.EXPORT_DATA,
            Action.VIEW_PROVIDER_USAGE,
            Action.MANAGE_MODEL_SETTINGS,
        },
    )


def test_credit_manager_cannot_access_another_company() -> None:
    user = make_user(Role.CREDIT_MANAGER, company_id="company-a")

    assert same_company(user, "company-a")
    assert not same_company(user, "company-b")


@pytest.mark.parametrize("role", [Role.MANAGER, Role.HR])
def test_leave_export_roles_have_only_chat_and_export_access(role: Role) -> None:
    assert_permissions(make_user(role), {Action.ASK_POLICY_QUESTION, Action.EXPORT_DATA})


def test_product_owner_can_access_all_companies() -> None:
    user = make_user(Role.PRODUCT_OWNER, company_id="company-a")

    assert same_company(user, "company-b")


def test_unknown_role_is_denied() -> None:
    user = Identity.model_construct(
        user_id="user-unknown",
        company_id="company-a",
        role="unknown",
    )

    assert not can(user, Action.ASK_POLICY_QUESTION)
    assert not same_company(user, "company-a")
    assert_forbidden(user, Action.ASK_POLICY_QUESTION)


def request_as(user: Identity, path: str) -> httpx.Response:
    async def request() -> httpx.Response:
        async def override_current_user(request: Request) -> Identity:
            request.state.identity = user
            return user

        app.dependency_overrides[get_current_user] = override_current_user
        transport = httpx.ASGITransport(app=app)
        try:
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://app",
            ) as client:
                return await client.get(path)
        finally:
            app.dependency_overrides.clear()

    return asyncio.run(request())


def test_credit_manager_route_enforces_role() -> None:
    allowed = request_as(make_user(Role.CREDIT_MANAGER), "/test/credit-manager")
    forbidden = request_as(make_user(Role.EMPLOYEE), "/test/credit-manager")

    assert allowed.status_code == 200
    assert allowed.json()["allowed"] is True
    assert forbidden.status_code == 403


def test_product_owner_route_enforces_role() -> None:
    allowed = request_as(make_user(Role.PRODUCT_OWNER), "/test/product-owner")
    forbidden = request_as(make_user(Role.CREDIT_MANAGER), "/test/product-owner")

    assert allowed.status_code == 200
    assert allowed.json()["allowed"] is True
    assert forbidden.status_code == 403
