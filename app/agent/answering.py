"""Generate short policy answers from verified search results."""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.cache.memory import MemoryCache, digest_key
from app.config import get_settings
from app.routing.llm_client import ModelCallError, RoutingSettings, call_with_routing, load_routing_settings
from app.routing.company import CredentialConfigurationError, load_company_assignments
from app.routing.router import CompanySetting, ModelSetting


INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
logger = logging.getLogger(__name__)
MAX_POLICY_PASSAGES = 8
SYSTEM_INSTRUCTION = Path(__file__).with_name("grounded_answer.txt").read_text()
GENERATION_CONFIG = {"max_output_tokens": 350, "temperature": 0.1}
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "supported": {"type": "boolean"},
        "answer": {"type": "string"},
        "source_ids": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["supported", "answer", "source_ids"],
}
_cache_settings = get_settings()


class AnswerGenerationError(RuntimeError):
    """The model did not return a usable grounded answer."""


class GroundedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supported: bool
    answer: str = Field(max_length=2000)
    source_ids: list[int]
    provider_usage: dict[str, str | int] = Field(default_factory=dict, exclude=True)


_ANSWER_CACHE = MemoryCache(
    name="grounded_answer",
    ttl_seconds=_cache_settings.answer_cache_ttl_seconds,
    max_entries=_cache_settings.answer_cache_max_entries,
    max_bytes=_cache_settings.answer_cache_max_bytes,
)


async def generate_grounded_answer(
    question: str, matches: list[dict[str, Any]], *, tenant_id: str | None = None,
    request_id: UUID | None = None, user_id: str | None = None,
) -> GroundedAnswer:
    """Synthesize retrieved passages; request calls use the routed provider."""

    settings = get_settings()
    passages = [
        {
            "id": number,
            "policy_name": match["source"]["policy_name"],
            "policy_id": match["source"].get("policy_code") or match["source"].get("policy_id"),
            "section": match["source"].get("section"),
            "version": match["source"]["version"],
            "page_number": match["source"]["page_number"],
            "text": match["text"],
        }
        for number, match in enumerate(matches[:MAX_POLICY_PASSAGES], start=1)
    ]
    if request_id is not None and user_id is not None and tenant_id is not None:
        try:
            company_assignments = await load_company_assignments(tenant_id)
        except CredentialConfigurationError as error:
            raise AnswerGenerationError("Company provider configuration is unavailable") from error
        if company_assignments is not None:
            return await _generate_routed(
                question, passages, tenant_id, user_id, request_id,
                company_assignments=company_assignments,
            )
        routing_settings = await load_routing_settings(tenant_id)
        models, _ = routing_settings
        light = models.get("light")
        if light is not None:
            key = digest_key(
                "routed_answer", tenant_id,
                (light.id, light.provider, light.model_name),
                question, passages, SYSTEM_INSTRUCTION,
            )
            result = await _ANSWER_CACHE.get_or_create(
                key, lambda: _generate_routed(
                    question, passages, tenant_id, user_id, request_id, routing_settings,
                ),
                cache_if=lambda answer: answer.supported,
                for_reuse=lambda answer: answer.model_copy(update={"provider_usage": {}}),
            )
            return result.value
        # Existing installations keep their Gemini answer path until the Qwen
        # seed migration is applied with a reachable endpoint configured.
    if settings.gemini_api_key is None:
        raise AnswerGenerationError("GEMINI_API_KEY is not configured")
    model = settings.gemini_generation_model.strip()
    if not model:
        raise AnswerGenerationError("GEMINI_GENERATION_MODEL is not configured")
    payload = {
        "model": model,
        "input": json.dumps(
            {"question": question, "policy_passages": passages}, ensure_ascii=False
        ),
        "system_instruction": SYSTEM_INSTRUCTION,
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": RESPONSE_SCHEMA,
        },
        "generation_config": GENERATION_CONFIG,
        "store": False,
    }
    if tenant_id:
        key = digest_key(
            "grounded_answer", tenant_id, payload,
            [
                (match.get("chunk_id"), match["source"].get("policy_id"),
                 match["source"].get("version"), match["source"].get("page_number"))
                for match in matches[:MAX_POLICY_PASSAGES]
            ],
        )
        result = await _ANSWER_CACHE.get_or_create(
            key, lambda: _generate_uncached(payload, model, len(passages), settings),
            cache_if=lambda answer: answer.supported,
            for_reuse=lambda answer: answer.model_copy(update={"provider_usage": {}}),
        )
        return result.value
    return await _generate_uncached(payload, model, len(passages), settings)


async def _generate_routed(
    question: str, passages: list[dict[str, Any]], company_id: str,
    user_id: str, request_id: UUID,
    routing_settings: RoutingSettings | None = None,
    company_assignments: tuple[dict[str, ModelSetting], CompanySetting] | None = None,
) -> GroundedAnswer:
    messages = [
        {"role": "system", "content": SYSTEM_INSTRUCTION +
         "\nReturn only a JSON object with supported (boolean), answer (string), and source_ids (integer array)."},
        {"role": "user", "content": json.dumps(
            {"question": question, "policy_passages": passages}, ensure_ascii=False,
        )},
    ]

    def validate(text: str) -> None:
        answer = GroundedAnswer.model_validate_json(text)
        if answer.supported:
            if not answer.answer.strip() or not answer.source_ids:
                raise ValueError("Model returned an uncited answer")
            if any(source_id not in range(1, len(passages) + 1) for source_id in answer.source_ids):
                raise ValueError("Model cited an unknown passage")

    try:
        reply = await call_with_routing(
            request_id, company_id, user_id, "policy_question", messages,
            has_personal_data=True, validate_response=validate,
            routing_settings=routing_settings,
            company_assignments=company_assignments, question=question,
        )
        return GroundedAnswer.model_validate_json(reply.text)
    except (ModelCallError, ValidationError, ValueError) as error:
        raise AnswerGenerationError("Policy answer generation failed") from error


async def _generate_uncached(
    payload: dict[str, Any], model: str, passage_count: int, settings: Any,
) -> GroundedAnswer:
    try:
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=settings.gemini_generation_timeout_seconds) as client:
                    response = await client.post(
                        INTERACTIONS_URL,
                        headers={"x-goog-api-key": settings.gemini_api_key.get_secret_value()},
                        json=payload,
                    )
                    response.raise_for_status()
                    interaction = response.json()
                break
            except httpx.HTTPError as error:
                if attempt or (
                    isinstance(error, httpx.HTTPStatusError)
                    and error.response.status_code == 429
                ):
                    raise
                await asyncio.sleep(0.5)
        if not isinstance(interaction, dict):
            raise ValueError("Gemini returned an invalid interaction")
        if interaction.get("state", interaction.get("status")) != "completed":
            raise ValueError("Gemini did not complete the answer")
        output = "".join(
            part["text"]
            for step in interaction["steps"]
            if step.get("type") == "model_output"
            for part in step["content"]
            if part.get("type") == "text"
        )
        answer = GroundedAnswer.model_validate_json(output)
    except (httpx.HTTPError, KeyError, TypeError, ValueError, ValidationError) as error:
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
        logger.warning(
            "Gemini answer generation failed: error=%s status=%s",
            type(error).__name__, status,
        )
        raise AnswerGenerationError("Gemini answer generation failed") from error

    usage = interaction.get("usage")
    metrics: dict[str, str | int] = {
        "provider": "gemini",
        "model": model,
    }
    if isinstance(usage, dict):
        for key in ("total_input_tokens", "total_output_tokens", "total_tokens"):
            value = usage.get(key)
            if type(value) is int and value >= 0:
                metrics[key] = value
    answer = answer.model_copy(update={"provider_usage": metrics})

    if answer.supported:
        if not answer.answer.strip() or not answer.source_ids:
            raise AnswerGenerationError("Gemini returned an uncited answer")
        if any(source_id not in range(1, passage_count + 1) for source_id in answer.source_ids):
            raise AnswerGenerationError("Gemini cited an unknown passage")
    return answer
