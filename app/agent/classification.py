"""Conservative classification for the current policy-only chat endpoint."""

import re
from dataclasses import dataclass
from typing import Literal

from app.credits.pricing import complexity_for_intent
from app.policies.query import is_policy_catalog_question, normalize_question, search_terms


Status = Literal["supported", "identity", "greeting", "catalog", "out_of_scope", "needs_clarification", "unsupported_intent"]


@dataclass(frozen=True)
class Classification:
    status: Status
    module: str | None = None
    intent: str | None = None
    complexity: str | None = None
    rag_intent: Literal["greeting", "catalog", "policy_question", "out_of_scope"] = "policy_question"
    confidence: float = 1.0


_MODULE_TERMS = {
    "hr_policies": {"policy", "policies", "handbook", "benefit", "benefits"},
    "leave": {"leave", "vacation", "chutti", "chutiyan", "time off", "sick days"},
    "attendance": {"attendance", "clock in", "check in", "timesheet", "shift"},
    "payroll": {"salary", "payroll", "payslip", "wage", "deduction"},
    "finance": {"reimbursement", "reimburse", "expense", "expenses", "claim"},
    "employee_information": {"profile", "personal information"},
}
_BALANCE_PHRASES = (
    "leave balance", "remaining leave", "leaves left", "days left",
    "how many leaves do i have", "how many leave days do i have",
)
_IDENTITY_QUESTIONS = {
    "who am i", "do you know who i am", "can you tell me who i am",
    "can you tell me who am i",
    "identify me", "what is my name", "what s my name", "tell me my name",
    "what is my role", "what s my role", "what is my employee id", "what is my user id",
    "what company do i work for", "which company do i work for",
    "who is talking to you", "who are you talking to",
}
_GREETINGS = {"hi", "hello", "hey", "good morning", "good afternoon", "good evening", "salam", "assalamualaikum"}
_POLICY_TERMS = {
    "probation", "confirmation", "salary", "deduction", "late", "lateness", "attendance",
    "leave", "appraisal", "increment", "bonus", "promotion", "overtime", "allowance",
    "expense", "expenses", "notice", "resignation", "termination", "gratuity", "eobi",
    "tax", "grace", "penalty", "fine", "policy", "policies", "hours", "conduct",
    "sick", "annual", "vacation", "payroll", "handbook", "benefit", "benefits",
}
_OUT_OF_SCOPE = (
    r"\bcapital of\b", r"\btell me a joke\b", r"\bweather\b", r"\bsports? score\b",
)


def classify_question(question: str) -> Classification:
    """Route clear policy questions; leave other HCM operations unexecuted."""

    normalized = " ".join(re.findall(r"[\w]+", normalize_question(question).casefold()))
    if not normalized:
        return Classification("needs_clarification", confidence=0.0)
    # Identity questions often include extra context (for example, "who am I
    # and what is my role in this company?"). Match the explicit identity
    # phrase within the question instead of requiring the whole question to
    # equal one allow-listed phrase.
    if any(phrase in normalized for phrase in _IDENTITY_QUESTIONS):
        return Classification("identity", "employee_information", "get_my_identity", rag_intent="out_of_scope")
    if normalized in _GREETINGS:
        return Classification("greeting", rag_intent="greeting")
    if is_policy_catalog_question(normalized):
        return Classification("catalog", "hr_policies", "search_policies", rag_intent="catalog")
    if any(phrase in normalized for phrase in _BALANCE_PHRASES):
        return Classification("unsupported_intent", "leave", "get_leave_balance", rag_intent="out_of_scope")
    if set(normalized.split()) & _POLICY_TERMS:
        intent = "search_policies"
        return Classification("supported", "hr_policies", intent, complexity_for_intent(intent))
    if any(re.search(pattern, normalized) for pattern in _OUT_OF_SCOPE):
        return Classification("out_of_scope", rag_intent="out_of_scope")
    if not search_terms(question):
        return Classification("needs_clarification", confidence=0.0, rag_intent="out_of_scope")
    matches = {
        module for module, terms in _MODULE_TERMS.items()
        if any(re.search(rf"\b{re.escape(term)}\b", normalized) for term in terms)
    }
    # Existing policy search normalization recognizes Roman Urdu and synonyms.
    terms = search_terms(question).split()
    if {"annual", "sick", "illness"} & set(terms):
        matches.add("leave")
    if not matches:
        intent = "search_policies"
        return Classification("supported", "hr_policies", intent, complexity_for_intent(intent), confidence=0.5)
    if "hr_policies" in matches or matches == {"leave"}:
        # An explicit policy request remains searchable across HCM topics.
        intent = "search_policies"
        return Classification("supported", "hr_policies", intent, complexity_for_intent(intent))
    intent = "search_policies"
    return Classification("supported", "hr_policies", intent, complexity_for_intent(intent), confidence=0.5)
