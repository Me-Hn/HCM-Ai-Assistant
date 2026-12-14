"""Settings-driven chat calls with a durable usage row for each attempt."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from time import perf_counter
from typing import Any
from uuid import UUID

import httpx
import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.routing.company import load_company_assignments
from app.routing.complexity import classify_complexity
from app.routing.router import CompanySetting, Level, ModelSetting, choose_model, choose_company_model
from app.usage.recorder import UsageRecord, record_usage


RoutingSettings = tuple[dict[Level, ModelSetting], dict[str, CompanySetting]]


class ModelCallError(RuntimeError):
    """The selected model could not return a usable response."""


class ProviderConfigurationError(ModelCallError):
    """A provider connection is unusable."""


@dataclass(frozen=True)
class ModelReply:
    text: str
    model_name: str | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None


async def load_routing_settings(company_id: str) -> RoutingSettings:
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, connect_timeout=5, row_factory=dict_row,
    ) as connection:
        rows = (await (await connection.execute(
            "SELECT id, level, provider, model_name, input_price_per_1k, output_price_per_1k "
            "FROM model_settings WHERE active = true"
        )).fetchall())
        company = await (await connection.execute(
            "SELECT strong_allowed, auto_fallback, strong_for_personal_data, light_model_id "
            "FROM company_settings WHERE company_id = %s", (company_id,),
        )).fetchone()
        override = None
        if company and company["light_model_id"] is not None:
            override = await (await connection.execute(
                """SELECT id, level, provider, model_name, input_price_per_1k,
                          output_price_per_1k FROM model_settings
                   WHERE id = %s AND level = 'light'""",
                (company["light_model_id"],),
            )).fetchone()
            if override is None:
                raise ModelCallError("Company Light model configuration is invalid")
    models: dict[Level, ModelSetting] = {
        row["level"]: ModelSetting(**row) for row in rows
    }
    if override:
        models["light"] = ModelSetting(**override)
    switches = {company_id: CompanySetting(
        strong_allowed=company["strong_allowed"],
        auto_fallback=company["auto_fallback"],
        strong_for_personal_data=company["strong_for_personal_data"],
    )} if company else {}
    return models, switches


async def call_with_routing(
    request_id: UUID, company_id: str, user_id: str, task_type: str,
    messages: list[dict[str, str]], has_personal_data: bool,
    *, validate_response: Callable[[str], None] | None = None,
    routing_settings: RoutingSettings | None = None,
    company_assignments: tuple[dict[str, ModelSetting], CompanySetting] | None = None,
    question: str | None = None,
) -> ModelReply:
    """Retry Light once; consult the router again before any Strong fallback."""

    dynamic = company_assignments if company_assignments is not None else (
        await load_company_assignments(company_id) if routing_settings is None else None
    )
    if dynamic is not None:
        return await _call_company_routing(
            request_id, company_id, user_id, task_type, messages,
            has_personal_data, dynamic, question, validate_response,
        )
    models, companies = routing_settings or await load_routing_settings(company_id)
    last_error: Exception | None = None
    for attempt in range(3):
        decision = choose_model(
            task_type, company_id, attempt, has_personal_data,
            models=models, company_settings=companies,
        )
        if decision.error or decision.setting is None:
            raise ModelCallError(decision.error or "Model routing failed") from last_error
        started = perf_counter()
        reply: ModelReply | None = None
        success = False
        try:
            reply = await _chat(messages, decision.setting)
            if not reply.text.strip():
                raise ModelCallError("Model returned an empty response")
            if validate_response is not None:
                validate_response(reply.text)
            success = True
            return reply
        except Exception as error:
            last_error = error
        finally:
            # A failed usage write must fail the request; never silently lose a call.
            await record_usage(UsageRecord(
                request_id=request_id, company_id=company_id, user_id=user_id,
                task_type=task_type, level=decision.level, provider=decision.provider,
                model_name=(reply.model_name or decision.model_name) if reply else decision.model_name,
                routing_reason=decision.reason,
                input_tokens=reply.input_tokens if reply else None,
                output_tokens=reply.output_tokens if reply else None,
                total_tokens=reply.total_tokens if reply else None,
                cost_estimate=_cost(reply, decision.setting) if reply else None,
                response_ms=max(0, round((perf_counter() - started) * 1000)),
                success=success, fallback_used=decision.fallback_used,
                fallback_reason=decision.fallback_reason,
            ))
        if decision.level == "strong":
            break
        if attempt == 0:
            await asyncio.sleep(0.5)
    raise ModelCallError("Model answer generation failed") from last_error


def _provider_failure(error: Exception) -> bool:
    if isinstance(error, (httpx.TimeoutException, httpx.RequestError, ProviderConfigurationError)):
        return True
    return isinstance(error, httpx.HTTPStatusError) and (
        error.response.status_code in {400, 401, 403, 404, 429} or error.response.status_code >= 500
    )


def _failure_reason(error: Exception) -> str:
    if isinstance(error, ProviderConfigurationError):
        return "provider_configuration"
    if isinstance(error, httpx.TimeoutException):
        return "timeout"
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 429:
            return "rate_limit"
        if status in {401, 403}:
            return "provider_authentication"
        if status in {400, 404}:
            return "provider_model_configuration"
        return "provider_unavailable"
    return "network_failure"


async def _call_company_routing(
    request_id: UUID, company_id: str, user_id: str, task_type: str,
    messages: list[dict[str, str]], has_personal_data: bool,
    dynamic: tuple[dict[str, ModelSetting], CompanySetting],
    question: str | None, validate_response: Callable[[str], None] | None,
) -> ModelReply:
    models, company = dynamic
    user_text = question if question is not None else next(
        (item["content"] for item in reversed(messages) if item["role"] == "user"), "",
    )
    classification = classify_complexity(user_text)
    tier = classification.complexity
    decision = choose_company_model(tier, models, company, has_personal_data)
    if decision.error:
        raise ModelCallError(decision.error)
    primary_error: Exception | None = None
    # At most two primary calls and one fallback call. Response validation and
    # business errors never replay the request on another provider.
    for attempt in range(2):
        started = perf_counter()
        reply = None
        success = False
        error_status = "success"
        try:
            reply = await _chat(messages, decision.setting)
            if not reply.text.strip():
                raise ModelCallError("Model returned an empty response")
            if validate_response:
                validate_response(reply.text)
            success = True
            return reply
        except Exception as error:
            primary_error = error
            error_status = "provider_failure" if _provider_failure(error) else "invalid_response"
            if not _provider_failure(error):
                raise ModelCallError("Model answer generation failed") from error
        finally:
            await record_usage(UsageRecord(
                request_id, company_id, user_id, task_type, tier,
                decision.provider, (reply.model_name or decision.model_name) if reply else decision.model_name,
                decision.reason, reply.input_tokens if reply else None,
                reply.output_tokens if reply else None,
                reply.total_tokens if reply else None,
                _cost(reply, decision.setting) if reply else None,
                max(0, round((perf_counter() - started) * 1000)), success,
                False, None, tier, classification.reason, tier,
                _failure_reason(primary_error) if error_status == "provider_failure" and primary_error else error_status,
            ))
        if isinstance(primary_error, (ProviderConfigurationError, httpx.HTTPStatusError)):
            break
        if attempt == 0:
            await asyncio.sleep(0.5)

    fallback_reason = _failure_reason(primary_error) if primary_error else "primary_provider_failure"
    fallback = choose_company_model(
        tier, models, company, has_personal_data,
        fallback=True, fallback_reason=fallback_reason,
    )
    if fallback.error:
        raise ModelCallError(fallback.error) from primary_error
    if (primary_error is not None and _failure_reason(primary_error) in
        {"provider_authentication", "provider_configuration"}
        and fallback.setting.id == decision.setting.id):
        raise ModelCallError("Fallback uses the failed provider connection") from primary_error
    started = perf_counter()
    reply = None
    success = False
    try:
        reply = await _chat(messages, fallback.setting)
        if not reply.text.strip():
            raise ModelCallError("Fallback returned an empty response")
        if validate_response:
            validate_response(reply.text)
        success = True
        return reply
    except Exception as error:
        raise ModelCallError("Primary and fallback providers failed") from error
    finally:
        await record_usage(UsageRecord(
            request_id, company_id, user_id, task_type, "fallback",
            fallback.provider, (reply.model_name or fallback.model_name) if reply else fallback.model_name,
            fallback.reason, reply.input_tokens if reply else None,
            reply.output_tokens if reply else None,
            reply.total_tokens if reply else None,
            _cost(reply, fallback.setting) if reply else None,
            max(0, round((perf_counter() - started) * 1000)), success,
            True, fallback_reason, tier, classification.reason, tier,
            "success" if success else "fallback_failure",
        ))


def _cost(reply: ModelReply, setting: ModelSetting) -> Decimal | None:
    if (reply.input_tokens is None or reply.output_tokens is None
        or setting.input_price_per_1k is None or setting.output_price_per_1k is None):
        return None
    return (
        Decimal(reply.input_tokens) * setting.input_price_per_1k
        + Decimal(reply.output_tokens) * setting.output_price_per_1k
    ) / Decimal(1000)


def _tokens(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


async def _chat(messages: list[dict[str, str]], setting: ModelSetting) -> ModelReply:
    if setting.company_scoped and not setting.api_key:
        raise ProviderConfigurationError("Company provider connection needs attention")
    if setting.provider == "groq":
        settings = get_settings()
        key = setting.api_key or (settings.groq_api_key.get_secret_value() if settings.groq_api_key else None)
        if not key:
            raise ProviderConfigurationError("GROQ_API_KEY is not configured")
        return await _openai_chat(
            messages, setting.model_name,
            base_url="https://api.groq.com/openai/v1",
            api_key=key,
            timeout=settings.groq_generation_timeout_seconds,
            reasoning_effort="low" if setting.model_name.startswith("openai/gpt-oss-") else None,
        )
    if setting.provider in {"qwen", "openai_compatible"}:
        return await _openai_chat(
            messages, setting.model_name,
            api_key=setting.api_key,
            reasoning_effort="none" if setting.provider == "qwen" else None,
        )
    if setting.provider == "gemini":
        return await _gemini_chat(messages, setting.model_name, api_key=setting.api_key)
    raise ProviderConfigurationError("Configured model provider is unsupported")


async def _openai_chat(
    messages: list[dict[str, str]], model_name: str, *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: float | None = None,
    reasoning_effort: str | None = None,
) -> ModelReply:
    settings = get_settings()
    base_url = (base_url if base_url is not None else settings.qwen3_base_url).strip().rstrip("/")
    if not base_url or not base_url.startswith(("http://", "https://")):
        raise ProviderConfigurationError("LLM base URL is not configured")
    headers = {}
    if api_key is None and settings.llm_api_key:
        api_key = settings.llm_api_key.get_secret_value()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": model_name, "messages": messages, "temperature": 0.1,
        "max_tokens": 700 if reasoning_effort == "low" else 350, "stream": False,
    }
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
    async with httpx.AsyncClient(timeout=timeout or settings.qwen3_generation_timeout_seconds) as client:
        response = await client.post(
            f"{base_url}/chat/completions", headers=headers,
            json=payload,
        )
        response.raise_for_status()
        body = response.json()
    usage = body.get("usage") or {}
    return ModelReply(
        text=body["choices"][0]["message"]["content"],
        model_name=body.get("model"),
        input_tokens=_tokens(usage.get("prompt_tokens")),
        output_tokens=_tokens(usage.get("completion_tokens")),
        total_tokens=_tokens(usage.get("total_tokens")),
    )


async def _gemini_chat(messages: list[dict[str, str]], model_name: str, *, api_key: str | None = None) -> ModelReply:
    settings = get_settings()
    api_key = api_key or (settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None)
    if not api_key:
        raise ProviderConfigurationError("Gemini credential is not configured")
    system = "\n".join(message["content"] for message in messages if message["role"] == "system")
    user = "\n".join(message["content"] for message in messages if message["role"] == "user")
    async with httpx.AsyncClient(timeout=settings.gemini_generation_timeout_seconds) as client:
        response = await client.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": api_key},
            json={"model": model_name, "input": user, "system_instruction": system,
                  "generation_config": {"max_output_tokens": 1024, "temperature": 0.1},
                  "store": False},
        )
        response.raise_for_status()
        body = response.json()
    if body.get("state", body.get("status")) != "completed":
        raise ModelCallError("Gemini did not complete the response")
    text = "".join(
        part["text"] for step in body["steps"] if step.get("type") == "model_output"
        for part in step["content"] if part.get("type") == "text"
    )
    usage = body.get("usage") or {}
    return ModelReply(
        text, body.get("model"), _tokens(usage.get("total_input_tokens")),
        _tokens(usage.get("total_output_tokens")), _tokens(usage.get("total_tokens")),
    )
