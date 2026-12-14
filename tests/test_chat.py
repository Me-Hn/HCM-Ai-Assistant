"""Focused checks for grounded chat responses."""

import asyncio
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
from app.tools.runner import ToolCreditError
from app.policies.query import search_terms
from app.policies.query import is_pdf_policy_count_question, is_policy_catalog_question
from app.tools import search_policies as search_tool


USER = Identity(user_id="employee-a1", company_id="company-a", role=Role.EMPLOYEE)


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


def test_credit_manager_identity_uses_admin_company_label() -> None:
    manager = Identity(user_id="manager-a", company_id="company-a", role=Role.CREDIT_MANAGER)
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question="Who am I?"), manager))
    assert "Admin company role" in response["answer"]
    assert "credit manager" not in response["answer"]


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


def test_policy_answer_has_no_visible_reference_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def search(_user, _name, _inputs, *, complete):
        return await complete({"found": True, "results": [{
            "text": "Employees must record attendance daily.",
            "source": {
                "policy_code": "HR-POL-00",
                "policy_name": "Attendance policy",
                "section": "Attendance policy",
                "version": 1,
                "page_number": 1,
            },
        }]}, uuid4())

    async def generate(_question, _matches, *, tenant_id=None):
        return answering.GroundedAnswer(
            supported=True,
            answer="Employees must record attendance daily.",
            source_ids=[1],
        )

    monkeypatch.setattr(chat, "run_tool", search)
    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    reply = asyncio.run(chat.ask_policy_question(
        chat.ChatQuestion(question="What is the attendance policy?"), USER,
    ))
    assert reply["answer"] == "Employees must record attendance daily."
    assert reply["sources"][0]["policy_id"] == "HR-POL-00"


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
