"""Tests for tool validation, credits, execution, and audit behavior."""

import asyncio
from pathlib import Path
import shutil
from typing import Any, Callable
from uuid import uuid4

import pytest
import httpx
from pydantic import SecretStr

import app.agent.answering as answering
import app.api.chat as chat
import app.audit.middleware as audit_middleware
import app.credits.rules as credit_rules
import app.policies as policies
import app.tools.runner as runner
from app.cache.memory import MemoryCache
from app.auth import Identity, Role
from app.config import get_settings
from app.connectors.mock import MockCreditConnector
from app.main import app


PROJECT_ROOT = Path(__file__).resolve().parents[1]
EMPLOYEE = Identity(
    user_id="employee-a1",
    company_id="company-a",
    role=Role.EMPLOYEE,
)
NO_CREDITS = Identity(
    user_id="employee-a2",
    company_id="company-a",
    role=Role.EMPLOYEE,
)
OWNER = Identity(user_id="product-owner", company_id="platform", role=Role.PRODUCT_OWNER)


@pytest.fixture
def tool_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_audit_records: Callable[[], list[dict[str, Any]]],
) -> MockCreditConnector:
    del tool_audit_records
    for filename in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(PROJECT_ROOT / "mock_data" / filename, tmp_path / filename)
    (tmp_path / "credit_ledger.jsonl").touch()
    connector = MockCreditConnector(tmp_path)
    connector.save_employee_balance(EMPLOYEE.user_id, 10)
    connector.save_employee_balance(NO_CREDITS.user_id, 0)
    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: connector)
    return connector


def run_tool(user: Identity, name: str, inputs: dict[str, Any]):
    return asyncio.run(runner.run_tool(user, name, inputs))


def test_product_owner_policy_search_does_not_need_credits(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
    audit_events: list[dict[str, Any]],
) -> None:
    async def search(*_args, **_kwargs):
        return []

    monkeypatch.setattr(policies, "search_policies", search)
    assert tool_store.get_employee_balance(OWNER.user_id)["balance"] == 0
    assert run_tool(OWNER, "search_policies", {"question": "annual leave policy"})["found"] is False
    assert tool_store.get_ledger_entries() == []
    assert tool_store.get_employee_balance(OWNER.user_id)["balance"] == 0
    usage = [event for event in audit_events if event["event_type"] == "credit_usage"]
    assert usage[0]["details"]["customer_credits_charged"] == 0


@pytest.fixture
def audit_events() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def tool_audit_records(
    monkeypatch: pytest.MonkeyPatch,
    audit_events: list[dict[str, Any]],
) -> Callable[[], list[dict[str, Any]]]:
    async def record_audit(**event: Any) -> None:
        audit_events.append(event)

    monkeypatch.setattr(credit_rules, "log_event", record_audit)
    monkeypatch.setattr(runner, "log_event", record_audit)
    return lambda: [
        event for event in reversed(audit_events) if event["event_type"] == "tool_call"
    ]


def test_runner_refuses_unknown_tool(
    tool_store: MockCreditConnector,
    tool_audit_records: Callable[[], list[dict[str, Any]]],
) -> None:
    del tool_store

    with pytest.raises(runner.UnknownToolError, match="not allowed"):
        run_tool(EMPLOYEE, "read_any_database", {})

    record = tool_audit_records()[0]
    assert record["action"] == "read_any_database"
    assert record["result"] == "denied"


def test_runner_does_not_charge_when_tool_fails(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = tool_store.get_employee_balance(EMPLOYEE.user_id)

    async def fail_search(*_: Any, **__: Any) -> list:
        raise RuntimeError("tool failed")

    monkeypatch.setattr(policies, "search_policies", fail_search)

    with pytest.raises(RuntimeError, match="tool failed"):
        run_tool(EMPLOYEE, "search_policies", {"question": "leave"})

    assert tool_store.get_employee_balance(EMPLOYEE.user_id) == before
    assert [entry["type"] for entry in tool_store.get_ledger_entries()] == [
        "charged", "refunded"
    ]


def test_manager_policy_search_failure_refunds_company_pool(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = tool_store.register_company("New company")
    tool_store.save_company_pool(company["id"], 5)
    manager = Identity(
        user_id=f"dev-manager-{company['id']}",
        company_id=company["id"], role=Role.CREDIT_MANAGER,
    )

    async def fail_search(*_: Any, **__: Any) -> list:
        raise RuntimeError("tool failed")

    monkeypatch.setattr(policies, "search_policies", fail_search)
    with pytest.raises(RuntimeError, match="tool failed"):
        run_tool(manager, "search_policies", {"question": "What is the probation period?"})

    assert tool_store.get_employee_balance(manager.user_id) is None
    assert tool_store.get_company(company["id"])["credit_pool"] == 5
    assert [entry["funding_source"] for entry in tool_store.get_ledger_entries()] == [
        "company_pool", "company_pool",
    ]


def test_manager_without_account_can_answer_policy_from_company_pool(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = tool_store.register_company("New company")
    tool_store.save_company_pool(company["id"], 5)
    manager = Identity(
        user_id=f"dev-manager-{company['id']}",
        company_id=company["id"], role=Role.CREDIT_MANAGER,
    )

    async def search(*_: Any, **__: Any) -> list[dict[str, Any]]:
        return [{
            "text": "3. Probation Period: 3 months.",
            "policy_id": "policy-1",
            "policy_code": "HR-POL-01",
            "policy_name": "Employment",
            "version": 1,
            "page_number": 2,
            "similarity": 0.99,
        }]

    async def generate(*_: Any, **__: Any) -> answering.GroundedAnswer:
        return answering.GroundedAnswer(
            supported=True, answer="The probation period is 3 months.", source_ids=[1],
        )

    monkeypatch.setattr(policies, "search_policies", search)
    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    response = asyncio.run(chat.ask_policy_question(
        chat.ChatQuestion(question="What is the probation period?"), manager,
    ))

    assert "3 months" in response["answer"]
    assert response["sources"][0]["policy_id"] == "HR-POL-01"
    assert tool_store.get_employee_balance(manager.user_id) is None
    assert tool_store.get_company(company["id"])["credit_pool"] == 3
    assert tool_store.get_ledger_entries()[0]["funding_source"] == "company_pool"


def test_runner_does_not_run_without_enough_credits(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def track_search(*_: Any, **__: Any) -> list:
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(policies, "search_policies", track_search)

    with pytest.raises(runner.ToolCreditError, match="Not enough"):
        run_tool(NO_CREDITS, "search_policies", {"question": "leave"})

    assert called is False
    assert tool_store.get_ledger_entries() == []


def test_runner_charges_exactly_once_after_success(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
    audit_events: list[dict[str, Any]],
) -> None:
    async def successful_search(*_: Any, **__: Any) -> list:
        return [
            {
                "text": "Employees receive leave.",
                "policy_id": str(uuid4()),
                "policy_name": "Leave",
                "version": 1,
                "page_number": 2,
                "similarity": 0.99,
            }
        ]

    monkeypatch.setattr(policies, "search_policies", successful_search)

    output = run_tool(EMPLOYEE, "search_policies", {"question": "leave"})
    ledger = tool_store.get_ledger_entries()

    assert output["found"] is True
    assert output["results"][0]["source"]["page_number"] == 2
    assert len(ledger) == 1
    assert ledger[0]["type"] == "charged"
    assert ledger[0]["amount"] == 2
    assert tool_store.get_employee_balance(EMPLOYEE.user_id)["balance"] == 8
    usage = [event for event in audit_events if event["event_type"] == "credit_usage"]
    assert len(usage) == 1
    assert usage[0]["details"] == {
        "status": "completed", "module": "hr_policies", "intent": "search_policies",
        "complexity": "Standard", "customer_credits_charged": 2,
    }


def test_cached_answer_still_charges_audits_and_requires_auth(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
    audit_events: list[dict[str, Any]],
) -> None:
    monkeypatch.setattr(answering, "_ANSWER_CACHE", MemoryCache(
        ttl_seconds=100, max_entries=10, max_bytes=100_000,
    ))
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("test-key"))
    provider_calls = []

    async def search(*_args, **_kwargs):
        return [{
            "chunk_id": 9, "text": "Annual leave is 20 days.",
            "policy_id": "policy-one", "policy_code": "HR-POL-04",
            "policy_name": "Leave", "version": 1, "page_number": 2,
            "similarity": 0.99,
        }]

    async def generate(*_args, **_kwargs):
        provider_calls.append(1)
        return answering.GroundedAnswer(
            supported=True, answer="Annual leave is 20 days.", source_ids=[1],
            provider_usage={"provider": "gemini", "total_tokens": 12},
        )

    async def record(**event):
        audit_events.append(event)

    monkeypatch.setattr(policies, "search_policies", search)
    monkeypatch.setattr(answering, "_generate_routed", generate)
    monkeypatch.setattr(chat, "log_event", record)
    monkeypatch.setattr(audit_middleware, "log_event", record)

    question = chat.ChatQuestion(question="What is the annual leave policy?")
    first = asyncio.run(chat.ask_policy_question(question, EMPLOYEE))
    second = asyncio.run(chat.ask_policy_question(question, EMPLOYEE))
    assert first == second
    assert first["sources"][0]["version"] == 1
    assert len(provider_calls) == 1
    assert tool_store.get_employee_balance(EMPLOYEE.user_id)["balance"] == 6
    assert [entry["type"] for entry in tool_store.get_ledger_entries()] == ["charged", "charged"]
    assert len([event for event in audit_events if event["event_type"] == "credit_usage"]) == 2
    assert len([event for event in audit_events if event["event_type"] == "tool_call"]) == 2
    assert len([event for event in audit_events if event["event_type"] == "provider_usage"]) == 1

    async def unauthenticated_request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://app.test",
        ) as client:
            return await client.post("/chat/ask", json={"question": question.question})

    assert asyncio.run(unauthenticated_request()).status_code == 401
    assert len(provider_calls) == 1


def test_identity_fields_in_inputs_are_ignored(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_user: Identity | None = None

    async def inspect_user(user: Identity, *_: Any, **__: Any) -> list:
        nonlocal seen_user
        seen_user = user
        return []

    monkeypatch.setattr(policies, "search_policies", inspect_user)

    output = run_tool(
        EMPLOYEE,
        "search_policies",
        {
            "question": "leave",
            "user_id": "employee-b1",
            "company_id": "company-b",
            "role": "product_owner",
        },
    )

    assert output == {
        "found": False,
        "message": "The HR policy knowledge base is empty.",
        "results": [],
    }
    assert seen_user == EMPLOYEE
    assert tool_store.get_ledger_entries()[0]["user_id"] == EMPLOYEE.user_id


def test_tool_output_text_is_not_written_to_audit(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
    tool_audit_records: Callable[[], list[dict[str, Any]]],
) -> None:
    secret = b"private-original-file-text"
    policy_id = str(uuid4())

    async def document(*_: Any, **__: Any) -> dict[str, Any]:
        return {
            "id": policy_id,
            "name": "Private",
            "version": 1,
            "file_name": "private.pdf",
            "file_type": "application/pdf",
            "content": secret,
        }

    monkeypatch.setattr(policies, "get_policy_document", document)

    output = run_tool(
        EMPLOYEE,
        "get_policy_document",
        {"policy_id": policy_id},
    )
    records = tool_audit_records()

    assert output["content"] == secret
    assert secret.decode() not in str(records)
    assert records[0]["details"] == {
        "tool_name": "get_policy_document",
        "result": "success",
        "price_level": "Standard",
    }


def test_invalid_inputs_do_not_charge(
    tool_store: MockCreditConnector,
) -> None:
    with pytest.raises(runner.ToolInputError):
        run_tool(EMPLOYEE, "search_policies", {"question": "   "})

    assert tool_store.get_ledger_entries() == []


@pytest.mark.parametrize("question", ["Tell me a joke"])
def test_out_of_scope_search_does_not_execute_or_charge(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    async def unexpected(*_: Any, **__: Any) -> list:
        raise AssertionError("Search must not execute")

    monkeypatch.setattr(policies, "search_policies", unexpected)
    with pytest.raises(runner.ToolInputError):
        run_tool(EMPLOYEE, "search_policies", {"question": question})
    assert tool_store.get_ledger_entries() == []


def test_client_price_and_complexity_cannot_override_server(
    tool_store: MockCreditConnector,
) -> None:
    for key in ("price", "price_level", "complexity", "authorized"):
        with pytest.raises(runner.ToolInputError):
            run_tool(EMPLOYEE, "search_policies", {"question": "leave", key: 0})
    assert tool_store.get_ledger_entries() == []


def test_failed_answer_completion_refunds_charge(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
    audit_events: list[dict[str, Any]],
) -> None:
    async def search(*_: Any, **__: Any) -> list:
        return [{"text": "policy", "policy_id": str(uuid4()), "policy_name": "Leave",
                 "version": 1, "page_number": 1}]

    async def fail_answer(_result: dict[str, Any], _request_id: Any) -> dict[str, Any]:
        raise RuntimeError("generation failed")

    monkeypatch.setattr(policies, "search_policies", search)
    before = tool_store.get_employee_balance(EMPLOYEE.user_id)["balance"]
    with pytest.raises(RuntimeError, match="generation failed"):
        asyncio.run(runner.run_tool(
            EMPLOYEE, "search_policies", {"question": "leave"}, complete=fail_answer
        ))
    assert tool_store.get_employee_balance(EMPLOYEE.user_id)["balance"] == before
    assert [entry["type"] for entry in tool_store.get_ledger_entries()] == ["charged", "refunded"]
    usage = [event for event in audit_events if event["event_type"] == "credit_usage"]
    assert len(usage) == 1
    assert usage[0]["details"]["status"] == "refunded"
    assert usage[0]["details"]["customer_credits_charged"] == 0


def test_cancelled_execution_refunds_charge(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def cancelled_search(*_: Any, **__: Any) -> list:
        raise asyncio.CancelledError()

    monkeypatch.setattr(policies, "search_policies", cancelled_search)
    before = tool_store.get_employee_balance(EMPLOYEE.user_id)["balance"]

    with pytest.raises(asyncio.CancelledError):
        run_tool(EMPLOYEE, "search_policies", {"question": "leave"})

    assert tool_store.get_employee_balance(EMPLOYEE.user_id)["balance"] == before
    assert [entry["type"] for entry in tool_store.get_ledger_entries()] == [
        "charged", "refunded"
    ]


def test_runner_enforces_timeout(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow_search(*_: Any, **__: Any) -> list:
        await asyncio.sleep(0.05)
        return []

    monkeypatch.setattr(policies, "search_policies", slow_search)
    monkeypatch.setattr(get_settings(), "tool_timeout_seconds", 0.001)

    with pytest.raises(runner.ToolTimeoutError):
        run_tool(EMPLOYEE, "search_policies", {"question": "leave"})

    assert [entry["type"] for entry in tool_store.get_ledger_entries()] == [
        "charged", "refunded"
    ]


def test_runner_enforces_call_limit_per_request(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def empty_search(*_: Any, **__: Any) -> list:
        return []

    monkeypatch.setattr(policies, "search_policies", empty_search)
    monkeypatch.setattr(get_settings(), "tool_call_limit_per_request", 1)

    async def call_twice() -> None:
        await runner.run_tool(EMPLOYEE, "search_policies", {"question": "leave"})
        with pytest.raises(runner.ToolCallLimitError):
            await runner.run_tool(
                EMPLOYEE,
                "search_policies",
                {"question": "leave"},
            )

    asyncio.run(call_twice())

    assert len(tool_store.get_ledger_entries()) == 1


def test_runner_denies_unknown_role_before_execution(
    tool_store: MockCreditConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False
    unknown_user = Identity.model_construct(
        user_id="unknown-user",
        company_id="company-a",
        role="unknown",
    )

    async def track_search(*_: Any, **__: Any) -> list:
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(policies, "search_policies", track_search)

    with pytest.raises(runner.ToolPermissionError):
        run_tool(unknown_user, "search_policies", {"question": "leave"})

    assert called is False
    assert tool_store.get_ledger_entries() == []
