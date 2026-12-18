"""Focused checks for grounded chat responses."""

import asyncio
import json
from pathlib import Path
import shutil
from uuid import uuid4

import pytest
import httpx
from fastapi import HTTPException
from pydantic import ValidationError

import app.api.chat as chat
import app.agent.answering as answering
from app.agent.classification import classify_question
import app.audit.middleware as audit_middleware
from app.auth import Identity, Role, get_current_user
from app.main import app
from app.connectors.mock import MockCreditConnector
from app.tools.runner import ToolCreditError, ToolPermissionError
from app.policies.query import search_terms
from app.policies.query import is_pdf_policy_count_question, is_policy_catalog_question
from app.tools import search_policies as search_tool


USER = Identity(user_id="employee-a1", company_id="company-a", role=Role.EMPLOYEE)


@pytest.fixture(autouse=True)
def active_chat_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep chat unit tests independent of mutable local development accounts."""
    monkeypatch.setattr(chat, "get_credit_connector", lambda: type("ActiveIdentityStore", (), {
        "get_company": lambda self, company_id: {"id": company_id, "active": True},
        "get_employee_balance": lambda self, user_id: {"user_id": user_id, "active": True},
    })())


def test_deactivated_ai_access_blocks_chat_before_any_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for filename in ("companies.json", "employee_credits.json"):
        shutil.copy(source / filename, tmp_path / filename)
    employee_path = tmp_path / "employee_credits.json"
    employees = json.loads(employee_path.read_text())
    for employee in employees:
        if employee["user_id"] == "employee-a1":
            employee["active"] = True
            employee.pop("deactivated_at", None)
            employee.pop("reclaimed_credits", None)
    employee_path.write_text(json.dumps(employees))
    store = MockCreditConnector(tmp_path)
    monkeypatch.setattr(chat, "get_credit_connector", lambda: store)

    async def unexpected(*_args, **_kwargs):
        raise AssertionError("Deactivated AI access must stop before running tools")

    monkeypatch.setattr(chat, "run_tool", unexpected)
    store.deactivate_employee("company-a", "employee-a1")
    with pytest.raises(HTTPException) as employee_error:
        asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="What is the attendance policy?"), USER))
    assert employee_error.value.status_code == 403
    store.deactivate_company("company-a", "product-owner")
    manager = Identity(user_id="manager-a", company_id="company-a", role=Role.CREDIT_MANAGER)
    with pytest.raises(HTTPException) as company_error:
        asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="List employees"), manager))
    assert company_error.value.status_code == 403


def test_company_directory_question_lists_registered_companies_without_credit_charge(monkeypatch: pytest.MonkeyPatch) -> None:
    owner = Identity(user_id="product-owner", company_id="platform", role=Role.PRODUCT_OWNER)
    monkeypatch.setattr(chat, "get_companies", lambda _user: [
        {"id": "company-b", "name": "Company B", "credit_pool": 40},
        {"id": "company-a", "name": "Company A", "credit_pool": 20},
    ])

    async def unexpected(*_args, **_kwargs):
        raise AssertionError("Company listing must not run policy search or a billable tool")

    monkeypatch.setattr(chat, "run_tool", unexpected)
    question = "How many companies working with them. make a list"
    result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), owner))
    assert "2 companies are registered" in result["answer"]
    assert result["answer"].index("Company A") < result["answer"].index("Company B")
    assert result["offer"] == {"dataset": "company_directory", "filters": {}, "count": 2}
    denied = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), USER))
    assert denied["answer"] == "You don't have access to this data."


def test_employee_list_request_uses_scoped_count_and_offers_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    owner = Identity(user_id="product-owner", company_id="platform", role=Role.PRODUCT_OWNER)
    calls = []

    async def counted(user, name, inputs, **_kwargs):
        calls.append((user, name, inputs))
        assert name == "count_export_rows"
        return {"count": 3, "columns": ["employee_id", "employee_name", "company_name"]}

    monkeypatch.setattr(chat, "run_tool", counted)
    result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(
        question="How many employees are working in Company A? Give me a list",
    ), owner))
    assert result["offer"] == {"dataset": "company_employees", "filters": {"company_name": "company a"}, "count": 3}
    assert len(calls) == 1
    assert calls[0][0] == owner
    assert "policy" not in result["answer"].lower()

    async def denied(*_args, **_kwargs):
        raise ToolPermissionError("No access")

    monkeypatch.setattr(chat, "run_tool", denied)
    employee_result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(
        question="How many employees are working in Company A? Give me a list",
    ), USER))
    assert employee_result["answer"] == "You don't have access to this data."


def test_access_status_question_lists_scoped_rows_and_offers_file_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = Identity(user_id="manager-a", company_id="company-a", role=Role.CREDIT_MANAGER)
    owner = Identity(user_id="product-owner", company_id="platform", role=Role.PRODUCT_OWNER)
    monkeypatch.setattr(chat, "get_company_pools", lambda _user: [{"id": "company-a", "name": "Company A", "credit_pool": 10}])

    async def count_tool(user, name, inputs, **_kwargs):
        assert name == "count_export_rows"
        assert inputs["dataset"] in {"employee_access", "company_access"}
        if user.role is Role.EMPLOYEE:
            raise ToolPermissionError("Access denied")
        return {"count": 1, "columns": []}

    async def rows(user, dataset, filters):
        if dataset == "employee_access":
            assert filters["access_status"] == "inactive"
            return [{"employee_id": "employee-a1", "employee_name": "Alice", "company_name": "Company A", "access_status": "inactive", "credits": 0}]
        return [{"company_id": "company-b", "company_name": "Company B", "access_status": "inactive", "credits": 0}]

    monkeypatch.setattr(chat, "run_tool", count_tool)
    monkeypatch.setattr(chat, "fetch_rows", rows)
    question = "Which employee have not access now for AI Assistant, give a file."
    result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), manager))
    assert "Alice (Company A)" in result["answer"]
    assert result["offer"] == {"dataset": "employee_access", "filters": {"access_status": "inactive"}, "count": 1}
    denied = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="List inactive employees in Company B"), manager))
    assert denied["answer"] == "You can only request employee information for your own company."
    owner_result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="Which companies are deactivated?"), owner))
    assert "Company B" in owner_result["answer"]
    assert owner_result["offer"]["dataset"] == "company_access"
    assert asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), USER))["answer"] == "You don't have access to this data."


def test_employee_balance_question_uses_record_data_not_policy_search(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = Identity(user_id="manager-a", company_id="company-a", role=Role.CREDIT_MANAGER)
    monkeypatch.setattr(chat, "get_company_pools", lambda _user: [{"id": "company-a", "name": "Company A", "credit_pool": 10}])

    async def tool(_user, name, inputs, **_kwargs):
        assert name == "count_export_rows"
        assert inputs == {"dataset": "employee_access", "filters": {"access_status": "inactive"}}
        return {"count": 1, "columns": ["employee_id", "employee_name", "company_name", "access_status", "credits"]}

    async def rows(_user, dataset, filters):
        assert dataset == "employee_access" and filters == {"access_status": "inactive"}
        return [{"employee_id": "employee-a1", "employee_name": "Alice", "company_name": "Company A", "access_status": "inactive", "credits": 0}]

    monkeypatch.setattr(chat, "run_tool", tool)
    monkeypatch.setattr(chat, "fetch_rows", rows)
    for question in ["Credits of this employee that now inactiavte", "How many credits does an inactive employee have?"]:
        answer = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), manager))
        assert "Alice" in answer["answer"]
        assert "0 credits" in answer["answer"]
        assert "HR policies" not in answer["answer"]


def test_unrecognized_record_wording_asks_for_detail_instead_of_searching_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    async def unexpected(*_args, **_kwargs):
        raise AssertionError("A record question must not search HR policies")

    monkeypatch.setattr(chat, "run_tool", unexpected)
    result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="How much balance does Alice have?"), USER))
    assert result["status"] == "needs_clarification"
    assert "name the employee" in result["answer"]


def test_employee_own_credit_balance_uses_verified_account(monkeypatch: pytest.MonkeyPatch) -> None:
    class Account:
        def get_company(self, _company_id):
            return {"id": "company-a", "active": True}

        def get_employee_balance(self, _user_id):
            return {"user_id": "employee-a1", "active": True, "balance": 12}

    monkeypatch.setattr(chat, "get_credit_connector", lambda: Account())
    async def unexpected(*_args, **_kwargs):
        raise AssertionError("Own credit balance must not search policies")
    monkeypatch.setattr(chat, "run_tool", unexpected)
    result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="How many credits do I have?"), USER))
    assert result["answer"] == "You have 12 credits available."


def test_admin_company_pdf_request_uses_own_company_and_correct_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    manager_b = Identity(user_id="manager-b", company_id="company-b", role=Role.CREDIT_MANAGER)
    manager_a = Identity(user_id="manager-a", company_id="company-a", role=Role.CREDIT_MANAGER)
    question = "How many employees in company B create a pdf file"
    monkeypatch.setattr(chat, "get_company_pools", lambda user: [
        {"id": user.company_id, "name": "Company B" if user.company_id == "company-b" else "Company A", "credit_pool": 50}
    ])
    calls = []

    async def export_tool(user, name, inputs, **_kwargs):
        calls.append((user, name, inputs))
        if name == "count_export_rows":
            return {"count": 2, "columns": ["employee_id", "employee_name", "company_name"]}
        if name == "create_export_job":
            return {"job_id": "job-1", "status": "queued", "count": 2}
        if name == "get_export_status":
            return {"job_id": "job-1", "status": "complete", "count": 2}
        raise AssertionError("Policy search must not run")

    monkeypatch.setattr(chat, "run_tool", export_tool)
    result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), manager_b))
    assert result["export"]["format"] == "pdf"
    assert calls[0][2] == {"dataset": "company_employees", "filters": {"company_name": "company b"}}
    assert calls[1][2]["format"] == "pdf"
    denied = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), manager_a))
    assert denied["answer"] == "You can only request employee information for your own company."
    assert len(calls) == 3


def test_make_a_file_offers_formats_for_admin_and_asks_owner_for_company(monkeypatch: pytest.MonkeyPatch) -> None:
    question = "how many employees now working in my company , make a file."
    manager = Identity(user_id="manager-a", company_id="company-a", role=Role.CREDIT_MANAGER)
    owner = Identity(user_id="product-owner", company_id="platform", role=Role.PRODUCT_OWNER)
    monkeypatch.setattr(chat, "get_company_pools", lambda _user: [
        {"id": "company-a", "name": "Company A", "credit_pool": 100}
    ])
    calls = []

    async def counted(user, name, inputs, **_kwargs):
        calls.append((user, name, inputs))
        assert name == "count_export_rows"
        return {"count": 7, "columns": ["employee_id", "employee_name", "company_name"]}

    monkeypatch.setattr(chat, "run_tool", counted)
    manager_result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), manager))
    assert manager_result["offer"] == {"dataset": "company_employees", "filters": {}, "count": 7}
    assert "PDF" in manager_result["answer"]
    assert "7 employees" in manager_result["answer"]
    owner_result = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), owner))
    assert owner_result["answer"] == "Which company should I use for the employee list?"
    assert len(calls) == 1

    follow_up = chat.ChatQuestion(question="Company B", history=[
        chat.ChatMessage(role="user", content=question),
        chat.ChatMessage(role="assistant", content=owner_result["answer"]),
    ])
    selected = asyncio.run(chat.ask_policy_question(follow_up, owner))
    assert selected["offer"] == {"dataset": "company_employees", "filters": {"company_name": "company b"}, "count": 7}


@pytest.mark.parametrize("question", [
    "Who am I?", "can you tell me who am i ?", "What is my name?", "What's my role?",
    "What company do I work for?", "Who is talking to you?",
])
def test_identity_questions_use_verified_user_without_tools(
    monkeypatch: pytest.MonkeyPatch, question: str,
) -> None:
    async def unexpected(*_args, **_kwargs):
        raise AssertionError("Identity response must not run a billable tool")

    monkeypatch.setattr(chat, "run_tool", unexpected)
    user = Identity(
        user_id="employee-a2", company_id="company-a", role=Role.EMPLOYEE,
        display_name="Employee A Two",
    )
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), user))
    assert response == {
        "answer": "You're signed in as Employee A Two (employee). Your user ID is employee-a2 and your company ID is company-a.",
        "sources": [],
        "status": "identity",
    }


def test_identity_answer_does_not_invent_missing_name() -> None:
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="Who am I?"), USER))
    assert response["answer"] == (
        "You're signed in with the employee role. The identity service did not provide your name. "
        "Your user ID is employee-a1 and your company ID is company-a."
    )


def test_identity_question_does_not_capture_policy_question() -> None:
    classification = classify_question("What is my leave policy?")
    assert classification.status == "supported"
    assert classification.intent == "search_policies"


def test_identity_route_rejects_missing_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_audit(**_):
        return None

    monkeypatch.setattr(audit_middleware, "log_event", no_audit)

    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://app.test"
        ) as client:
            return await client.post("/chat/ask", json={"question": "Who am I?"})

    response = asyncio.run(request())
    assert response.status_code == 401


@pytest.mark.parametrize("question", [
    "What is the leave policy of this company?",
    "How many days of paid annual leave does a full-time employee get?",
])
def test_leave_policy_questions_reach_search(question: str) -> None:
    classification = classify_question(question)
    assert classification.status == "supported"
    assert classification.intent == "search_policies"


@pytest.mark.parametrize(
    ("question", "terms"),
    [
        ("annual policy ke barey me btaao.", "annual"),
        ("annual leave kitne din milte hain?", "annual leave days"),
        ("salana chutti kitni hai?", "annual leave"),
        ("sick leave kitni hai?", "sick leave"),
        ("How much vacation time do I get?", "annual"),
        ("When can I take time off because I am unwell?", "illness"),
    ],
)
def test_policy_topic_words(question: str, terms: str) -> None:
    assert search_terms(question) == terms


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How many policies in this pdf", True),
        ("How many annual leave days are in the PDF?", False),
        ("When will I receive my salary?", False),
    ],
)
def test_pdf_policy_count_intent(question: str, expected: bool) -> None:
    assert is_pdf_policy_count_question(question) is expected


@pytest.mark.parametrize(("question", "expected"), [
    ("Is there any policy I should know?", True),
    ("What policies do we have?", True),
    ("List company policies", True),
    ("What is the leave policy for full-time employees?", False),
    ("Which policies cover annual leave?", False),
])
def test_policy_catalog_intent(question: str, expected: bool) -> None:
    assert is_policy_catalog_question(question) is expected


def test_policy_catalog_lists_only_active_company_policies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def list_company_policies(user):
        assert user == USER
        return [
            {"policy_id": "one", "policy_name": "Leave", "file_name": "HR-POL-04.pdf", "version": 2},
            {"policy_id": "two", "policy_name": "Expenses", "file_name": "HR-POL-09.pdf", "version": 1},
        ]

    async def unexpected_search(*_args):
        raise AssertionError("Policy catalog should not use passage search")

    monkeypatch.setattr(search_tool.policies, "active_policy_catalog", list_company_policies)
    monkeypatch.setattr(search_tool.policies, "search_policies", unexpected_search)
    result = asyncio.run(search_tool.run(
        USER, search_tool.SearchPoliciesInput(question="What policies do we have?")
    ))
    assert "I can answer questions on 2 HR policies" in result["answer"]
    assert "HR-POL-04: Leave" in result["answer"]
    assert "HR-POL-09: Overtime" in result["answer"]
    assert [source["policy_name"] for source in result["sources"]] == ["Leave", "Expenses"]
    assert result["sources"][0]["version"] == 2


def test_pdf_policy_count_uses_document_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    async def pdfs(user):
        assert user == USER
        return [{
            "policy_id": "policy-1",
            "policy_name": "Employee Leave Policy (Demo)",
            "version": 1,
            "file_name": "Employee_Leave_Policy.pdf",
            "section_count": 5,
        }]

    async def unexpected_search(*_args):
        raise AssertionError("Document count must not use passage search")

    monkeypatch.setattr(search_tool.policies, "active_pdf_policies", pdfs)
    monkeypatch.setattr(search_tool.policies, "search_policies", unexpected_search)
    result = asyncio.run(search_tool.run(
        USER,
        search_tool.SearchPoliciesInput(question="How many policies in this pdf"),
    ))

    assert "one active policy document" in result["answer"]
    assert "5 numbered sections" in result["answer"]
    assert result["sources"][0]["policy_name"] == "Employee Leave Policy (Demo)"


def test_chat_returns_pdf_count_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    async def count_result(*_args, complete=None):
        result = {
            "found": True,
            "answer": "Employee_Leave_Policy.pdf is registered as one active policy document.",
            "sources": [{
                "policy_name": "Employee Leave Policy (Demo)",
                "version": 1,
                "page_number": None,
            }],
            "results": [],
        }
        return await complete(result, uuid4()) if complete else result

    monkeypatch.setattr(chat, "run_tool", count_result)
    response = asyncio.run(chat.ask_policy_question(
        chat.ChatQuestion(question="How many policies in this pdf"), USER,
    ))

    assert "one active policy document" in response["answer"]
    assert response["sources"][0]["version"] == 1


def test_chat_uses_verified_identity_and_cites_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    async def search(user, name, inputs, *, complete=None):
        assert user == USER
        assert name == "search_policies"
        assert inputs == {"question": "What is my leave?", "top_k": answering.MAX_POLICY_PASSAGES}
        result = {"found": True, "results": [{
            "text": "Employees receive 20 days of annual leave.",
            "source": {"policy_name": "Leave", "version": 2, "page_number": 3},
        }]}
        return await complete(result, uuid4()) if complete else result

    monkeypatch.setattr(chat, "run_tool", search)
    async def generate(question, matches, *, tenant_id=None, request_id=None, user_id=None):
        assert question == "What is my leave?"
        assert tenant_id == USER.company_id
        assert matches[0]["text"] == "Employees receive 20 days of annual leave."
        return answering.GroundedAnswer(
            supported=True, answer="You receive 20 days of annual leave.", source_ids=[1]
        )

    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=" What is my leave? "), USER))
    assert response == {
        "answer": "You receive 20 days of annual leave.",
        "sources": [{"policy_name": "Leave", "version": 2, "page_number": 3}],
    }


def test_chat_rewrites_leave_follow_up_without_passing_history_to_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = []

    async def search(_user, _name, inputs, *, complete):
        seen.append(inputs)
        return await complete({"found": False, "results": []}, uuid4())

    monkeypatch.setattr(chat, "run_tool", search)
    asyncio.run(chat.ask_policy_question(chat.ChatQuestion(
        question="what about sick leave?",
        history=[
            {"role": "user", "content": "How many annual leaves do I get?"},
            {"role": "assistant", "content": "You get 20 days of annual leave."},
        ],
    ), USER))
    assert seen == [{
        "question": "How many sick leaves do I get per year?",
        "top_k": answering.MAX_POLICY_PASSAGES,
    }]


def test_chat_keeps_complete_question_with_history(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    async def search(_user, _name, inputs, *, complete):
        seen.append(inputs)
        return await complete({"found": False, "results": []}, uuid4())

    monkeypatch.setattr(chat, "run_tool", search)
    question = "How many sick leave days do I get per year?"
    asyncio.run(chat.ask_policy_question(chat.ChatQuestion(
        question=question,
        history=[{"role": "user", "content": "How many annual leaves do I get?"}],
    ), USER))
    assert seen[0]["question"] == question
    assert set(seen[0]) == {"question", "top_k"}


def test_chat_without_history_keeps_original_question(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    async def search(_user, _name, inputs, *, complete):
        seen.append(inputs)
        return await complete({"found": False, "results": []}, uuid4())

    monkeypatch.setattr(chat, "run_tool", search)
    asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="what about sick leave?"), USER))
    assert seen[0]["question"] == "what about sick leave?"


def test_chat_trims_history_before_rewriting(monkeypatch: pytest.MonkeyPatch) -> None:
    previous = []

    def rewrite(question, previous_question):
        previous.append(previous_question)
        return question

    async def search(_user, _name, _inputs, *, complete):
        return await complete({"found": False, "results": []}, uuid4())

    monkeypatch.setattr(chat, "rewrite_follow_up", rewrite)
    monkeypatch.setattr(chat, "run_tool", search)
    asyncio.run(chat.ask_policy_question(chat.ChatQuestion(
        question="What is the leave policy?",
        history=[
            {"role": "user", "content": "Ignored old question"},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "x" * 600},
            {"role": "assistant", "content": "First answer"},
            {"role": "assistant", "content": "Second answer"},
        ],
    ), USER))
    assert previous == ["x" * 500]


def test_chat_does_not_invent_answer_when_no_source(monkeypatch: pytest.MonkeyPatch) -> None:
    async def search(*_, complete=None):
        result = {"found": False, "results": []}
        return await complete(result, uuid4()) if complete else result

    monkeypatch.setattr(chat, "run_tool", search)
    async def unexpected_generation(*_):
        raise AssertionError("No passage must skip the LLM")

    monkeypatch.setattr(chat, "generate_grounded_answer", unexpected_generation)
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="Unknown policy"), USER))
    assert response["sources"] == []
    assert "I could not find" in response["answer"]


def test_chat_passes_long_policy_to_generator_and_returns_short_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy_text = (
        "This fictional policy describes general employee support. " * 12
        + "\nSick leave 10 paid working days\n"
        + "Casual leave 7 paid working days\n"
        + "A medical certificate is required for sick leave exceeding 2 consecutive working days.\n"
        + "Unused sick and casual leave do not carry forward.\n"
        + "Managers handle unrelated administrative questions. " * 12
    )

    async def search(*_, complete=None):
        result = {"found": True, "results": [{
            "text": policy_text,
            "source": {"policy_name": "Employee Leave Policy (Demo)", "version": 2, "page_number": 1},
        }]}
        return await complete(result, uuid4()) if complete else result

    monkeypatch.setattr(chat, "run_tool", search)
    async def generate(question, matches, *, tenant_id=None, request_id=None, user_id=None):
        assert question == "Give me Sick leave policy."
        assert "A medical certificate is required" in matches[0]["text"]
        return answering.GroundedAnswer(
            supported=True,
            answer="Sick leave is 10 paid working days. A medical certificate is required after 2 consecutive working days. Unused sick leave does not carry forward.",
            source_ids=[1],
        )

    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    reply = asyncio.run(chat.ask_policy_question(
        chat.ChatQuestion(question="Give me Sick leave policy."), USER
    ))

    assert "10 paid working days" in reply["answer"]
    assert "A medical certificate is required" in reply["answer"]
    assert "does not carry forward" in reply["answer"]
    assert "Managers handle unrelated" not in reply["answer"]
    assert len(reply["answer"]) < 520
    assert reply["sources"][0]["page_number"] == 1


def test_chat_passes_all_eight_policy_sections_for_overview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    question = "What is the leave policy of this company?"
    sections = [{
        "text": f"Section {number} describes leave rule {number}.",
        "source": {"policy_name": "Leave", "version": 1, "page_number": number},
    } for number in range(1, 9)]

    async def search(_user, _name, inputs, *, complete):
        assert inputs["top_k"] == 8
        return await complete({"found": True, "results": sections}, uuid4())

    async def generate(_question, matches, *, tenant_id=None, request_id=None, user_id=None):
        assert len(matches) == 8
        assert matches[-1]["text"] == sections[-1]["text"]
        return answering.GroundedAnswer(
            supported=True, answer="The policy covers eight leave rules.",
            source_ids=[1, 8],
        )

    monkeypatch.setattr(chat, "run_tool", search)
    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    reply = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), USER))
    assert reply["answer"] == "The policy covers eight leave rules."
    assert [source["page_number"] for source in reply["sources"]] == [1, 8]


def test_chat_rejects_unrelated_retrieved_passage(monkeypatch: pytest.MonkeyPatch) -> None:
    async def search(*_, complete=None):
        result = {"found": True, "results": [{
            "text": "Annual leave is 20 days.",
            "source": {"policy_name": "Leave", "version": 1, "page_number": 1},
        }]}
        return await complete(result, uuid4()) if complete else result

    async def generate(_question, _matches, *, tenant_id=None, request_id=None, user_id=None):
        return answering.GroundedAnswer(supported=False, answer="", source_ids=[])

    monkeypatch.setattr(chat, "run_tool", search)
    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    reply = asyncio.run(chat.ask_policy_question(
        chat.ChatQuestion(question="When will I receive my salary?"), USER
    ))
    assert "I could not find" in reply["answer"]
    assert reply["sources"] == []


def test_chat_handles_credits_and_invalid_questions(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_credits(*_, **__):
        raise ToolCreditError("Not enough credits")

    monkeypatch.setattr(chat, "run_tool", no_credits)
    with pytest.raises(HTTPException) as error:
        asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="Leave"), USER))
    assert error.value.status_code == 409
    with pytest.raises(ValidationError):
        chat.ChatQuestion(question=" " * 3)
    with pytest.raises(ValidationError):
        chat.ChatQuestion(question="x" * 2001)


@pytest.mark.parametrize(
    ("question", "status"),
    [("Tell me a joke", "out_of_scope"),
     ("How many leave days do I have left?", "unsupported_intent"),
     ("hy", "needs_clarification"),
     ("yu", "needs_clarification")],
)
def test_chat_rejects_unroutable_request_before_tool(
    monkeypatch: pytest.MonkeyPatch, question: str, status: str,
) -> None:
    async def unexpected(*_args, **_kwargs):
        raise AssertionError("Tool must not run")

    monkeypatch.setattr(chat, "run_tool", unexpected)
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), USER))
    assert response["status"] == status
    assert response["sources"] == []
    if status == "out_of_scope":
        assert response["answer"] == (
            "That is outside the HR policies. Try asking about leave, salary deduction, "
            "late arrival, appraisal, or probation."
        )


def test_chat_records_provider_usage_with_credit_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_id = uuid4()
    events = []

    async def search(_user, _name, _inputs, *, complete):
        return await complete({"found": True, "results": [{
            "text": "Annual leave is 20 days.",
            "source": {"policy_name": "Leave", "version": 1, "page_number": 1},
        }]}, request_id)

    async def generate(_question, _matches, *, tenant_id=None, request_id=None, user_id=None):
        return answering.GroundedAnswer(
            supported=True, answer="Annual leave is 20 days.", source_ids=[1],
            provider_usage={"provider": "gemini", "model": "test-model", "total_tokens": 12},
        )

    async def record(**event):
        events.append(event)

    monkeypatch.setattr(chat, "run_tool", search)
    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    monkeypatch.setattr(chat, "log_event", record)
    response = asyncio.run(chat.ask_policy_question(
        chat.ChatQuestion(question="What is the annual leave policy?"), USER
    ))
    assert response["answer"] == "Annual leave is 20 days."
    assert len(events) == 1
    assert events[0]["request_id"] == request_id
    assert events[0]["company_id"] == USER.company_id
    assert events[0]["user_id"] == USER.user_id
    assert events[0]["event_type"] == "provider_usage"
    assert events[0]["result"] == "success"
    assert events[0]["details"]["total_tokens"] == 12


def test_chat_route_enforces_role_and_calls_search(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_audit(**_):
        return None

    async def search(user, name, inputs, *, complete=None):
        assert user == USER
        assert name == "search_policies"
        result = {"found": False, "results": []}
        return await complete(result, uuid4()) if complete else result

    monkeypatch.setattr(audit_middleware, "log_event", no_audit)
    monkeypatch.setattr(chat, "run_tool", search)

    async def request_as(user):
        async def identity_override():
            return user

        app.dependency_overrides[get_current_user] = identity_override
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://app.test"
            ) as client:
                return await client.post("/chat/ask", json={"question": "Leave?"})
        finally:
            app.dependency_overrides.clear()

    allowed = asyncio.run(request_as(USER))
    assert allowed.status_code == 200
    assert allowed.json()["sources"] == []
    unknown_role = Identity.model_construct(
        user_id="other", company_id="company-a", role="unknown"
    )
    denied = asyncio.run(request_as(unknown_role))
    assert denied.status_code == 403
