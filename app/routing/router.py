"""Pure routing rules. Provider calls and database reads live elsewhere."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal


Level = Literal["light", "strong", "simple", "medium", "complex", "fallback"]
SIMPLE_TASKS = frozenset({"leave_balance", "profile_lookup", "short_rewrite"})
STRONG_TASKS = frozenset({"long_summary", "workflow_reasoning"})


@dataclass(frozen=True)
class ModelSetting:
    id: int
    level: Level
    provider: str
    model_name: str
    input_price_per_1k: Decimal | None
    output_price_per_1k: Decimal | None
    api_key: str | None = field(default=None, repr=False)
    fallback_max_complexity: str | None = None
    company_scoped: bool = False


@dataclass(frozen=True)
class CompanySetting:
    strong_allowed: bool = False
    auto_fallback: bool = False
    strong_for_personal_data: bool = False


@dataclass(frozen=True)
class RouteDecision:
    level: Level | None
    provider: str | None
    model_name: str | None
    reason: str
    setting: ModelSetting | None
    error: str | None = None
    fallback_used: bool = False
    fallback_reason: str | None = None


def choose_model(
    task_type: str,
    company_id: str,
    light_failures: int,
    has_personal_data: bool,
    *,
    models: dict[Level, ModelSetting],
    company_settings: dict[str, CompanySetting],
) -> RouteDecision:
    """Choose from a settings snapshot; never ask an AI to choose its model."""

    company = company_settings.get(company_id, CompanySetting())
    allowed = company.strong_allowed and (
        not has_personal_data or company.strong_for_personal_data
    )
    if task_type == "policy_question":
        if light_failures >= 2:
            return _error("Policy question Light failed twice")
        return _select("light", "policy question -> Light", models)

    if light_failures >= 2:
        if allowed and company.auto_fallback:
            return _select(
                "strong", "Light failed twice -> Strong fallback", models,
                fallback_used=True, fallback_reason="Light failed twice",
            )
        return _error("Light failed twice; Strong fallback is not allowed")

    if task_type in STRONG_TASKS:
        if allowed:
            return _select("strong", f"{task_type} -> Strong", models)
        reason = "personal data is not allowed on Strong" if (
            has_personal_data and company.strong_allowed
        ) else "Strong is disabled for this company"
        return _select("light", f"{task_type} -> Light; {reason}", models)

    return _select("light", f"{task_type or 'unknown task'} -> Light", models)


def _select(
    level: Level, reason: str, models: dict[Level, ModelSetting], *,
    fallback_used: bool = False, fallback_reason: str | None = None,
) -> RouteDecision:
    setting = models.get(level)
    if setting is None:
        return _error(f"No active {level} model is configured")
    return RouteDecision(
        level, setting.provider, setting.model_name, reason, setting,
        fallback_used=fallback_used, fallback_reason=fallback_reason,
    )


def _error(reason: str) -> RouteDecision:
    return RouteDecision(None, None, None, reason, None, error=reason)


def choose_company_model(
    complexity: Literal["simple", "medium", "complex"],
    models: dict[str, ModelSetting], company: CompanySetting,
    has_personal_data: bool, *, fallback: bool = False,
    fallback_reason: str | None = None,
) -> RouteDecision:
    """Apply the same company plan switches to primary and fallback choices."""
    if complexity == "complex" and not company.strong_allowed:
        return _error("Complex models are disabled for this company")
    if complexity == "complex" and has_personal_data and not company.strong_for_personal_data:
        return _error("Personal data is not allowed on complex models")
    tier = "fallback" if fallback else complexity
    setting = models.get(tier)
    if setting is None:
        return _error(f"No {tier} model is configured for this company")
    if fallback and setting.api_key is None:
        return _error("Fallback provider connection needs attention")
    if fallback:
        if not company.auto_fallback:
            return _error("Automatic fallback is disabled for this company")
        order = {"simple": 0, "medium": 1, "complex": 2}
        if order.get(setting.fallback_max_complexity or "", -1) < order[complexity]:
            return _error("Fallback model is not allowed for this complexity")
    return RouteDecision(
        tier, setting.provider, setting.model_name,
        f"{complexity} -> {tier}", setting,
        fallback_used=fallback, fallback_reason=fallback_reason,
    )
