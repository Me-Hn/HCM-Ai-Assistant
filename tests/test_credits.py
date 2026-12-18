"""Tests for credit data access and business rules."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import shutil
from typing import Any
from uuid import uuid4

import pytest

import app.credits.rules as credit_rules
from app.auth import Identity, Role
from app.connectors.mock import ConnectorDataError, MockCreditConnector
from app.credits import (
    AlreadyRefunded,
    CreditNotFound,
    InsufficientCredits,
    InvalidAmount,
    PermissionDenied,
    PriceNotFound,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPANY_USERS = {
    "company-a": ["manager-a", "employee-a1", "employee-a2"],
    "company-b": ["manager-b", "employee-b1", "employee-b2"],
}


@pytest.fixture
def credit_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[MockCreditConnector, list[dict[str, Any]]]:
    for filename in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(PROJECT_ROOT / "mock_data" / filename, tmp_path / filename)
    employee_path = tmp_path / "employee_credits.json"
    employees = json.loads(employee_path.read_text())
    for employee in employees:
        if employee["user_id"] in {"employee-a1", "employee-a2"}:
            employee["active"] = True
            employee.pop("deactivated_at", None)
            employee.pop("reclaimed_credits", None)
            employee["balance"] = 65 if employee["user_id"] == "employee-a1" else 0
    employee_path.write_text(json.dumps(employees))
    (tmp_path / "credit_ledger.jsonl").touch()

    connector = MockCreditConnector(tmp_path)
    audit_events: list[dict[str, Any]] = []

    async def record_audit(**event: Any) -> None:
        audit_events.append(event)

    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: connector)
    monkeypatch.setattr(credit_rules, "log_event", record_audit)
    return connector, audit_events


def run(operation: Any) -> Any:
    return asyncio.run(operation)


def user(user_id: str, company_id: str, role: Role) -> Identity:
    return Identity(user_id=user_id, company_id=company_id, role=role)


def company_total(connector: MockCreditConnector, company_id: str) -> int:
    company = connector.get_company(company_id)
    assert company is not None
    employee_total = 0
    for user_id in COMPANY_USERS[company_id]:
        employee = connector.get_employee_balance(user_id)
        assert employee is not None
        employee_total += employee["balance"]
    return company["credit_pool"] + employee_total


def test_credit_lifecycle_balances_ledger_and_audit(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, audit_events = credit_store
    owner = user("product-owner", "platform", Role.PRODUCT_OWNER)
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)

    starting_total = company_total(connector, "company-a")
    ledger_snapshots: list[list[dict[str, Any]]] = [[]]

    run(credit_rules.give_company_credits(owner, "company-a", 10))
    assert company_total(connector, "company-a") == starting_total + 10
    ledger_snapshots.append(deepcopy(connector.get_ledger_entries()))

    run(credit_rules.assign_credits(manager, "employee-a1", 5))
    assert company_total(connector, "company-a") == starting_total + 10
    ledger_snapshots.append(deepcopy(connector.get_ledger_entries()))

    charge_entry = run(credit_rules.charge(employee, "get_leave_balance", "Simple"))
    assert company_total(connector, "company-a") == starting_total + 9
    ledger_snapshots.append(deepcopy(connector.get_ledger_entries()))

    run(credit_rules.refund(employee, charge_entry["id"]))
    assert company_total(connector, "company-a") == starting_total + 10
    ledger_snapshots.append(deepcopy(connector.get_ledger_entries()))

    for previous, current in zip(ledger_snapshots, ledger_snapshots[1:]):
        assert len(current) == len(previous) + 1
        assert current[: len(previous)] == previous

    assert [entry["type"] for entry in ledger_snapshots[-1]] == [
        "given",
        "assigned",
        "charged",
        "refunded",
    ]
    assert [event["action"] for event in audit_events] == [
        "give_company_credits",
        "assign_credits",
        "charge",
        "refund",
    ]


def test_cannot_assign_more_than_company_pool(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, audit_events = credit_store
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    company_before = connector.get_company("company-a")
    employee_before = connector.get_employee_balance("employee-a1")

    with pytest.raises(InsufficientCredits):
        run(credit_rules.assign_credits(manager, "employee-a1", company_before["credit_pool"] + 1))

    assert connector.get_company("company-a") == company_before
    assert connector.get_employee_balance("employee-a1") == employee_before
    assert connector.get_ledger_entries() == []
    assert audit_events == []


def test_concurrent_assignments_cannot_overspend_company_pool(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    connector.save_company_pool("company-a", 2)
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)

    def attempt(employee_id: str) -> str:
        try:
            run(credit_rules.assign_credits(manager, employee_id, 2))
            return "assigned"
        except InsufficientCredits:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, ("employee-a1", "employee-a2")))

    assert sorted(outcomes) == ["assigned", "denied"]
    assert connector.get_company("company-a")["credit_pool"] == 0
    assert len(connector.get_ledger_entries()) == 1


def test_employee_cannot_assign_credits(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)

    with pytest.raises(PermissionDenied):
        run(credit_rules.assign_credits(employee, "employee-a2", 1))

    assert connector.get_ledger_entries() == []


def test_credit_manager_cannot_touch_another_company(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    other = connector.register_employee("company-b", "Cross-company colleague")
    company_b_before = connector.get_company("company-b")
    employee_b_before = connector.get_employee_balance(other["id"])

    with pytest.raises(PermissionDenied):
        run(credit_rules.assign_credits(manager, other["id"], 1))

    assert connector.get_company("company-b") == company_b_before
    assert connector.get_employee_balance(other["id"]) == employee_b_before
    assert connector.get_ledger_entries() == []


def test_only_product_owner_can_give_company_credits(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    company_before = connector.get_company("company-a")

    with pytest.raises(PermissionDenied):
        run(credit_rules.give_company_credits(manager, "company-a", 10))

    assert connector.get_company("company-a") == company_before
    assert connector.get_ledger_entries() == []


def test_check_balance_uses_configured_prices(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    employee_with_credits = user("employee-a1", "company-a", Role.EMPLOYEE)
    employee_without_credits = user("employee-a2", "company-a", Role.EMPLOYEE)

    assert credit_rules.check_balance(employee_with_credits, "Heavy")
    assert not credit_rules.check_balance(employee_without_credits, "Simple")
    with pytest.raises(PriceNotFound):
        credit_rules.check_balance(employee_with_credits, "Unknown")


def test_charge_fails_without_enough_credits(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, audit_events = credit_store
    employee = user("employee-a2", "company-a", Role.EMPLOYEE)

    with pytest.raises(InsufficientCredits):
        run(credit_rules.charge(employee, "create_export_job", "Complex"))

    assert connector.get_employee_balance("employee-a2")["balance"] == 0
    assert connector.get_ledger_entries() == []
    assert audit_events == []


def test_credit_manager_without_personal_account_uses_company_pool(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    company = connector.register_company("New company")
    connector.save_company_pool(company["id"], 5)
    manager = user(f"dev-manager-{company['id']}", company["id"], Role.CREDIT_MANAGER)
    request_id = uuid4()

    assert connector.get_employee_balance(manager.user_id) is None
    assert credit_rules.check_balance(manager, "Standard")
    assert credit_rules.check_amount(manager, 5)
    assert not credit_rules.check_amount(manager, 6)

    charged = run(credit_rules.charge(
        manager, "search_policies", "Standard", request_id=request_id,
    ))
    assert charged["funding_source"] == "company_pool"
    assert charged["amount"] == 2
    assert charged["balance_after"] == 3
    assert connector.get_company(company["id"])["credit_pool"] == 3
    assert run(credit_rules.charge(
        manager, "search_policies", "Standard", request_id=request_id,
    )) == charged
    assert len(connector.get_ledger_entries()) == 1

    refunded = run(credit_rules.refund(manager, charged["id"]))
    assert refunded["funding_source"] == "company_pool"
    assert refunded["balance_after"] == 5
    assert connector.get_company(company["id"])["credit_pool"] == 5
    with pytest.raises(AlreadyRefunded):
        run(credit_rules.refund(manager, charged["id"]))


def test_credit_manager_pool_is_checked_before_charging(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    connector.save_company_pool("company-a", 1)
    assert connector.get_employee_balance(manager.user_id)["balance"] == 0

    with pytest.raises(InsufficientCredits):
        run(credit_rules.charge(manager, "search_policies", "Standard"))
    assert connector.get_company("company-a")["credit_pool"] == 1
    assert connector.get_company("company-b")["credit_pool"] >= 0
    assert connector.get_ledger_entries() == []

    missing = user("dev-manager-missing", "missing", Role.CREDIT_MANAGER)
    with pytest.raises(CreditNotFound):
        run(credit_rules.charge(missing, "search_policies", "Standard"))


def test_refund_works_once_only(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    balance_before = connector.get_employee_balance("employee-a1")["balance"]

    charge_entry = run(credit_rules.charge(employee, "search_policies", "Standard"))
    run(credit_rules.refund(employee, charge_entry["id"]))

    assert connector.get_employee_balance("employee-a1")["balance"] == balance_before
    assert len(connector.get_ledger_entries()) == 2

    with pytest.raises(AlreadyRefunded):
        run(credit_rules.refund(employee, charge_entry["id"]))

    assert connector.get_employee_balance("employee-a1")["balance"] == balance_before
    assert len(connector.get_ledger_entries()) == 2


def test_charge_request_id_is_idempotent(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    request_id = uuid4()
    before = connector.get_employee_balance(employee.user_id)["balance"]

    first = run(credit_rules.charge(employee, "search_policies", "Standard", request_id=request_id))
    second = run(credit_rules.charge(employee, "search_policies", "Standard", request_id=request_id))

    assert first == second
    assert connector.get_employee_balance(employee.user_id)["balance"] == before - 2
    assert len(connector.get_ledger_entries()) == 1
    with pytest.raises(credit_rules.CreditError):
        run(credit_rules.charge(employee, "get_policy_document", "Standard", request_id=request_id))
    run(credit_rules.refund(employee, first["id"]))
    with pytest.raises(credit_rules.CreditError):
        run(credit_rules.charge(employee, "search_policies", "Standard", request_id=request_id))


def test_allocation_and_assignment_retries_do_not_move_credits_twice(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    owner = user("product-owner", "platform", Role.PRODUCT_OWNER)
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    allocation_id, assignment_id = uuid4(), uuid4()
    pool_before = connector.get_company("company-a")["credit_pool"]
    employee_before = connector.get_employee_balance("employee-a2")["balance"]

    given = run(credit_rules.give_company_credits(owner, "company-a", 4, request_id=allocation_id))
    assert run(credit_rules.give_company_credits(owner, "company-a", 4, request_id=allocation_id)) == given
    assigned = run(credit_rules.assign_credits(manager, "employee-a2", 3, request_id=assignment_id))
    assert run(credit_rules.assign_credits(manager, "employee-a2", 3, request_id=assignment_id)) == assigned

    assert connector.get_company("company-a")["credit_pool"] == pool_before + 1
    assert connector.get_employee_balance("employee-a2")["balance"] == employee_before + 3
    assert len(connector.get_ledger_entries()) == 2
    with pytest.raises(credit_rules.CreditError):
        run(credit_rules.assign_credits(manager, "employee-a2", 4, request_id=assignment_id))
    with pytest.raises(credit_rules.CreditError):
        run(credit_rules.give_company_credits(owner, "company-b", 4, request_id=allocation_id))


def test_known_operation_rejects_client_selected_lower_price(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    before = connector.get_employee_balance(employee.user_id)

    with pytest.raises(credit_rules.CreditError):
        run(credit_rules.charge(employee, "search_policies", "Simple"))

    assert connector.get_employee_balance(employee.user_id) == before
    assert connector.get_ledger_entries() == []


@pytest.mark.parametrize(
    ("action", "level"),
    [
        ("get_leave_balance", "Simple"),
        ("search_policies", "Standard"),
        ("create_export_job", "Complex"),
    ],
)
def test_charge_uses_fixed_price_for_each_complexity(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
    action: str,
    level: str,
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    configured_price = connector.get_price_list()[level]
    connector.save_employee_balance(employee.user_id, configured_price)

    entry = run(credit_rules.charge(employee, action, level))

    assert entry["amount"] == configured_price
    assert entry["intent"] == action
    assert entry["complexity"] == level
    assert connector.get_employee_balance(employee.user_id)["balance"] == 0


def test_other_employee_cannot_refund_charge(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    other = user("employee-a2", "company-a", Role.EMPLOYEE)
    cross_company = user("employee-b1", "company-b", Role.EMPLOYEE)
    entry = run(credit_rules.charge(employee, "search_policies", "Standard"))
    before = connector.get_employee_balance(employee.user_id)

    for requester in (other, cross_company):
        with pytest.raises(PermissionDenied):
            run(credit_rules.refund(requester, entry["id"]))

    assert connector.get_employee_balance(employee.user_id) == before
    assert [item["type"] for item in connector.get_ledger_entries()] == ["charged"]


def test_unknown_operation_is_not_charged(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    before = connector.get_employee_balance(employee.user_id)

    with pytest.raises(credit_rules.CreditError, match="no configured credit price"):
        run(credit_rules.charge(employee, "unclassified_operation", "Simple"))

    assert connector.get_employee_balance(employee.user_id) == before
    assert connector.get_ledger_entries() == []


def test_failed_ledger_write_does_not_change_balances(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, _ = credit_store
    connector.save_company_pool("company-a", max(2, connector.get_company("company-a")["credit_pool"]))
    owner = user("product-owner", "platform", Role.PRODUCT_OWNER)
    manager = user("manager-a", "company-a", Role.CREDIT_MANAGER)
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    company_before = connector.get_company("company-a")
    employee_before = connector.get_employee_balance(employee.user_id)

    def unavailable(_entry: Any) -> None:
        raise ConnectorDataError("Ledger unavailable")

    monkeypatch.setattr(connector, "append_ledger_entry", unavailable)
    for operation in (
        lambda: credit_rules.give_company_credits(owner, "company-a", 2),
        lambda: credit_rules.assign_credits(manager, employee.user_id, 2),
        lambda: credit_rules.charge(employee, "search_policies", "Standard"),
    ):
        with pytest.raises(ConnectorDataError):
            run(operation())
        assert connector.get_company("company-a") == company_before
        assert connector.get_employee_balance(employee.user_id) == employee_before
    assert connector.get_ledger_entries() == []


def test_failed_refund_ledger_write_keeps_charge_intact(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    charged = run(credit_rules.charge(employee, "search_policies", "Standard"))
    before = connector.get_employee_balance(employee.user_id)

    def unavailable(_entry: Any) -> None:
        raise ConnectorDataError("Ledger unavailable")

    monkeypatch.setattr(connector, "append_ledger_entry", unavailable)
    with pytest.raises(ConnectorDataError):
        run(credit_rules.refund(employee, charged["id"]))

    assert connector.get_employee_balance(employee.user_id) == before
    assert [entry["type"] for entry in connector.get_ledger_entries()] == ["charged"]


def test_concurrent_charges_cannot_overspend_one_balance(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    connector.save_employee_balance(employee.user_id, 2)

    def attempt() -> str:
        try:
            run(credit_rules.charge(employee, "search_policies", "Standard"))
            return "charged"
        except InsufficientCredits:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(outcomes) == ["charged", "denied"]
    assert connector.get_employee_balance(employee.user_id)["balance"] == 0
    assert [entry["type"] for entry in connector.get_ledger_entries()] == ["charged"]


def test_mock_storage_rejects_negative_balances(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    company_before = connector.get_company("company-a")
    employee_before = connector.get_employee_balance("employee-a1")
    with pytest.raises(ConnectorDataError):
        connector.save_company_pool("company-a", -1)
    with pytest.raises(ConnectorDataError):
        connector.save_employee_balance("employee-a1", -1)
    assert connector.get_company("company-a") == company_before
    assert connector.get_employee_balance("employee-a1") == employee_before


def test_forged_company_or_role_cannot_spend(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store
    before = connector.get_employee_balance("employee-a1")
    with pytest.raises(credit_rules.CreditNotFound):
        run(credit_rules.charge(user("employee-a1", "company-b", Role.EMPLOYEE), "search_policies", "Standard"))
    with pytest.raises(PermissionDenied):
        run(credit_rules.charge(user("employee-a1", "company-a", Role.CREDIT_MANAGER), "search_policies", "Standard"))
    assert connector.get_employee_balance("employee-a1") == before
    assert connector.get_ledger_entries() == []


def test_charge_audit_failure_restores_balance(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    before = connector.get_employee_balance(employee.user_id)["balance"]

    async def audit_unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(credit_rules, "_audit_move", audit_unavailable)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        run(credit_rules.charge(employee, "search_policies", "Standard"))
    assert connector.get_employee_balance(employee.user_id)["balance"] == before
    assert [entry["type"] for entry in connector.get_ledger_entries()] == ["charged", "refunded"]


def test_charge_audit_cancellation_restores_balance(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, _ = credit_store
    employee = user("employee-a1", "company-a", Role.EMPLOYEE)
    before = connector.get_employee_balance(employee.user_id)["balance"]

    async def cancelled_audit(*_args: Any, **_kwargs: Any) -> None:
        raise asyncio.CancelledError()

    monkeypatch.setattr(credit_rules, "_audit_move", cancelled_audit)
    with pytest.raises(asyncio.CancelledError):
        run(credit_rules.charge(employee, "search_policies", "Standard"))

    assert connector.get_employee_balance(employee.user_id)["balance"] == before
    assert [entry["type"] for entry in connector.get_ledger_entries()] == [
        "charged", "refunded"
    ]


@pytest.mark.parametrize("bad_amount", [0, -1, 1.5, True])
def test_bad_amounts_are_rejected(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
    bad_amount: Any,
) -> None:
    connector, _ = credit_store
    owner = user("product-owner", "platform", Role.PRODUCT_OWNER)

    with pytest.raises(InvalidAmount):
        run(credit_rules.give_company_credits(owner, "company-a", bad_amount))

    assert connector.get_ledger_entries() == []


def test_seed_data_has_two_isolated_companies(
    credit_store: tuple[MockCreditConnector, list[dict[str, Any]]],
) -> None:
    connector, _ = credit_store

    for company_id, users in COMPANY_USERS.items():
        assert connector.get_company(company_id) is not None
        assert len(users) == 3
        assert all(
            connector.get_employee_balance(user_id)["company_id"] == company_id
            for user_id in users
        )
