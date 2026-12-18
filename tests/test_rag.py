"""Routing and grounded-answer regressions using synthetic policy passages.

The real HR-POL PDFs are not in this repository; these tests do not certify their
contents or a live Gemini/PostgreSQL retrieval index.
"""

import asyncio
import re
from uuid import uuid4

import pytest

from app.agent.answering import GroundedAnswer
from app.agent.classification import classify_question
import app.api.chat as chat
from app.auth import Identity, Role
from app.policies.catalog import CATALOG
from app.policies.query import rewrite_queries
from app.tools import search_policies as search_tool


USER = Identity(user_id="employee-a1", company_id="company-a", role=Role.EMPLOYEE)


@pytest.fixture(autouse=True)
def active_rag_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Synthetic policy tests do not depend on mutable mock account status."""
    monkeypatch.setattr(chat, "get_credit_connector", lambda: type("ActiveIdentityStore", (), {
        "get_company": lambda self, company_id: {"id": company_id, "active": True},
        "get_employee_balance": lambda self, user_id: {"user_id": user_id, "active": True},
    })())
CASES = [
    ("What is the probation period?", "HR-POL-01", "3 months"),
    ("Can you tell me the probation policy in this company for an employee, please?", "HR-POL-01", "3 months"),
    ("When does confirmation follow probation?", "HR-POL-01", "confirmation"),
    ("What are the working hours?", "HR-POL-02", "working hours"),
    ("Please explain the attendance policy.", "HR-POL-02", "attendance"),
    ("How do I record attendence?", "HR-POL-02", "attendance"),
    ("late fine for 9:20 AM?", "HR-POL-03", "PKR 300"),
    ("Can you tell me about late arrival charges?", "HR-POL-03", "late arrival"),
    ("Is there a grace period for lateness?", "HR-POL-03", "grace period"),
    ("What is the annual leave policy?", "HR-POL-04", "annual leave"),
    ("Could you explain sick leave for an employee?", "HR-POL-04", "sick leave"),
    ("Please tell me about casual leave.", "HR-POL-04", "casual leave"),
    ("How is daily salary calculated?", "HR-POL-05", "divided by 30"),
    ("When is salary payment made?", "HR-POL-05", "salary payment"),
    ("Please explain salary structure here.", "HR-POL-05", "salary structure"),
    ("Maximum deduction in a month?", "HR-POL-06", "50 percent"),
    ("Can you tell me about salary deduction?", "HR-POL-06", "salary deduction"),
    ("Are tax and EOBI excluded from the deduction cap?", "HR-POL-06", "tax and EOBI"),
    ("How does performance appraisal work?", "HR-POL-07", "performance appraisal"),
    ("Please explain the appraisal cycle.", "HR-POL-07", "appraisal"),
    ("What is the employee performance review policy?", "HR-POL-07", "performance"),
    ("How are increments decided?", "HR-POL-08", "increment"),
    ("Can you explain bonus eligibility?", "HR-POL-08", "bonus"),
    ("What is the promotion policy?", "HR-POL-08", "promotion"),
    ("How does overtime work?", "HR-POL-09", "overtime"),
    ("Please explain allowances for employees.", "HR-POL-09", "allowances"),
    ("Can I claim work expenses?", "HR-POL-09", "expenses"),
    ("What is the code of conduct?", "HR-POL-10", "code of conduct"),
    ("Please explain disciplinary action.", "HR-POL-10", "disciplinary action"),
    ("What are the resignation and exit rules?", "HR-POL-10", "exit"),
]


@pytest.mark.parametrize(("question", "policy_id", "fact"), CASES)
def test_policy_questions_route_to_grounded_answer(
    monkeypatch: pytest.MonkeyPatch, question: str, policy_id: str, fact: str,
) -> None:
    classification = classify_question(question)
    assert classification.rag_intent == "policy_question"
    assert classification.status == "supported"

    async def search(_user, _tool, _inputs, *, complete):
        passage = {
            "text": f"{fact} is stated in {CATALOG[policy_id]}.",
            "source": {
                "policy_id": "stored-uuid", "policy_code": policy_id,
                "policy_name": CATALOG[policy_id], "version": 1, "page_number": 1,
            },
        }
        return await complete({"found": True, "results": [passage]}, uuid4())

    async def generate(_question, matches, *, tenant_id=None, request_id=None, user_id=None):
        return GroundedAnswer(supported=True, answer=matches[0]["text"], source_ids=[1])

    monkeypatch.setattr(chat, "run_tool", search)
    monkeypatch.setattr(chat, "generate_grounded_answer", generate)
    response = asyncio.run(chat.ask_policy_question(chat.ChatQuestion(question=question), USER))
    assert response["sources"][0]["policy_id"] == policy_id
    assert fact in response["answer"]
    assert "I'm your HCM AI assistant" not in response["answer"]


def test_probation_rewrite_is_compact() -> None:
    query = rewrite_queries("Can you tell me what is the probation policy in this company for an employee, please?")[0]
    assert 3 <= len(query.split()) <= 10
    assert "probation" in query and "confirmation" in query


def test_catalog_regression_lists_exactly_ten_indexed_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    async def indexed(_user):
        return [{
            "policy_id": str(number), "policy_name": topic,
            "file_name": f"{code}.pdf", "version": 1,
        } for number, (code, topic) in enumerate(CATALOG.items(), 1)]

    monkeypatch.setattr(search_tool.policies, "active_policy_catalog", indexed)
    question = "how many policies can I know through you?"
    assert classify_question(question).rag_intent == "catalog"
    result = asyncio.run(search_tool.run(USER, search_tool.SearchPoliciesInput(question=question)))
    assert "10 HR policies" in result["answer"]
    assert set(re.findall(r"HR-POL-\d{2}", result["answer"])) == set(CATALOG)
    assert len(result["sources"]) == 10


def test_only_real_greeting_uses_greeting_route() -> None:
    assert classify_question("Hello!").rag_intent == "greeting"
    assert classify_question("What is the capital of France?").rag_intent == "out_of_scope"
    assert classify_question("What is the probation period?").rag_intent == "policy_question"
