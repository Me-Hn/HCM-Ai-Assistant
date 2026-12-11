"""Fixed-price routing and conservative chat classification."""

import json
from pathlib import Path
import shutil

import pytest

from app.agent.classification import classify_question
from app.connectors.mock import MockCreditConnector
from app.credits.pricing import UnknownIntent, complexity_for_intent, price_for_intent


@pytest.fixture
def prices(tmp_path: Path) -> MockCreditConnector:
    source = Path(__file__).resolve().parents[1] / "mock_data" / "price_list.json"
    shutil.copy(source, tmp_path / source.name)
    return MockCreditConnector(tmp_path)


@pytest.mark.parametrize(
    ("intent", "level", "amount"),
    [
        ("get_leave_balance", "Simple", 1),
        ("search_policies", "Standard", 2),
    ],
)
def test_known_intent_price(prices: MockCreditConnector, intent: str, level: str, amount: int) -> None:
    assert complexity_for_intent(intent) == level
    assert price_for_intent(prices, intent) == amount


def test_price_change_does_not_change_intent_routing(prices: MockCreditConnector) -> None:
    prices.prices_path.write_text(json.dumps({"Simple": 3, "Standard": 7, "Complex": 11}))
    assert complexity_for_intent("search_policies") == "Standard"
    assert price_for_intent(prices, "search_policies") == 7


def test_unknown_intent_has_no_automatic_price(prices: MockCreditConnector) -> None:
    with pytest.raises(UnknownIntent):
        price_for_intent(prices, "unknown_operation")


def test_export_price_is_not_taken_from_legacy_price_list(prices: MockCreditConnector) -> None:
    assert complexity_for_intent("create_export_job") == "Complex"
    with pytest.raises(UnknownIntent):
        price_for_intent(prices, "create_export_job")


@pytest.mark.parametrize(
    "question",
    [
        "What is the annual leave policy?",
        "How much vacation time do I get?",
        "Salana chutti kitni hai?",
        "What does the employee leave policy say?",
        "What is the salary policy?",
    ],
)
def test_equivalent_policy_questions_map_to_same_intent(question: str) -> None:
    result = classify_question(question)
    assert (result.status, result.intent, result.complexity) == (
        "supported", "search_policies", "Standard"
    )


@pytest.mark.parametrize(
    ("question", "status"),
    [
        ("Tell me a joke", "out_of_scope"),
        ("How many leave days do I have?", "unsupported_intent"),
        ("Show my salary and leave balance", "unsupported_intent"),
    ],
)
def test_unsupported_or_ambiguous_questions_are_not_priced(question: str, status: str) -> None:
    result = classify_question(question)
    assert result.status == status
    assert result.status != "supported"
