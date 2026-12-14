"""Model routing remains deterministic and settings driven."""

from dataclasses import replace
from decimal import Decimal

from app.routing.router import CompanySetting, ModelSetting, choose_model


MODELS = {
    "light": ModelSetting(1, "light", "qwen", "configured-light", Decimal(0), Decimal(0)),
    "strong": ModelSetting(2, "strong", "gemini", "configured-strong", Decimal(0), Decimal(0)),
}


def route(task="policy_question", failures=0, personal=False, company=None, models=None):
    return choose_model(
        task, "company-a", failures, personal, models=models or MODELS,
        company_settings={"company-a": company or CompanySetting()},
    )


def test_policy_question_never_uses_strong():
    company = CompanySetting(True, True, True)
    assert route(company=company).level == "light"
    assert route(failures=2, company=company).error
    assert route(failures=2, company=company).level is None


def test_strong_requires_company_and_personal_data_permission():
    assert route("long_summary").level == "light"
    assert route("long_summary", personal=True, company=CompanySetting(True)).level == "light"
    assert route("long_summary", company=CompanySetting(True)).level == "strong"
    assert route("long_summary", personal=True, company=CompanySetting(True, False, True)).level == "strong"


def test_simple_fallback_requires_all_switches_for_personal_data():
    for company in (CompanySetting(), CompanySetting(True), CompanySetting(True, True)):
        assert route("leave_balance", failures=2, personal=True, company=company).error
    result = route("leave_balance", failures=2, personal=True, company=CompanySetting(True, True, True))
    assert result.level == "strong"
    assert result.fallback_used


def test_unknown_defaults_to_light_and_model_name_comes_from_settings():
    assert route("new_task").level == "light"
    models = {**MODELS, "light": replace(MODELS["light"], model_name="changed-in-settings")}
    assert route(models=models).model_name == "changed-in-settings"
