"""Optional model reranking of a small hybrid candidate set."""

import json
import logging
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx

from app.cache.memory import MemoryCache, digest_key
from app.config import get_settings
from app.usage.recorder import UsageRecord, record_usage


logger = logging.getLogger(__name__)
PROMPT = Path(__file__).with_name("rerank.txt").read_text()
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GENERATION_CONFIG = {"temperature": 0, "max_output_tokens": 160}
_cache_settings = get_settings()
_RERANK_CACHE: MemoryCache[list[int] | None] = MemoryCache(
    name="rerank",
    ttl_seconds=_cache_settings.rerank_cache_ttl_seconds,
    max_entries=_cache_settings.rerank_cache_max_entries,
    max_bytes=_cache_settings.rerank_cache_max_bytes,
)


async def rerank(
    question: str, candidates: list[dict[str, Any]], *, tenant_id: str | None = None,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    """Use Gemini as a reranker; preserve hybrid order when the call fails."""

    settings = get_settings()
    if not settings.rag_llm_rerank or settings.gemini_api_key is None or len(candidates) < 2:
        return candidates
    if settings.tool_timeout_seconds <= (
        settings.rag_rerank_timeout_seconds * 2 + settings.rag_rerank_reserve_seconds
    ):
        logger.debug("rag llm_rerank_skipped=insufficient_timeout_budget")
        return candidates
    ids = [candidate["chunk_id"] for candidate in candidates]
    payload = {
        "model": settings.gemini_generation_model,
        "input": json.dumps({
            "question": question,
            "candidates": [{"id": item["chunk_id"], "text": item["text"][:1200]} for item in candidates],
        }, ensure_ascii=False),
        "system_instruction": PROMPT,
        "response_format": {
            "type": "text", "mime_type": "application/json",
            "schema": {
                "type": "object",
                "properties": {"ranking": {"type": "array", "items": {"type": "integer"}}},
                "required": ["ranking"],
            },
        },
        "generation_config": GENERATION_CONFIG,
        "store": False,
    }
    if tenant_id:
        key = digest_key(
            "rerank", tenant_id, payload,
            [(item["chunk_id"], item["text"], item.get("policy_id"), item.get("version"))
             for item in candidates],
        )
        ranking = (await _RERANK_CACHE.get_or_create(
            key, lambda: _call_reranker(
                payload, ids, settings, company_id=tenant_id, user_id=user_id,
            ) if user_id else _call_reranker(payload, ids, settings),
            cache_if=lambda value: value is not None,
        )).value
    else:
        ranking = await _call_reranker(payload, ids, settings)
    if ranking is None:
        return candidates
    by_id = {candidate["chunk_id"]: candidate for candidate in candidates}
    return [by_id[chunk_id] for chunk_id in ranking]


async def _call_reranker(
    payload: dict[str, Any], ids: list[int], settings: Any, *,
    company_id: str | None = None, user_id: str | None = None,
) -> list[int] | None:
    request_id = uuid4()
    for attempt in range(2):
        started = perf_counter()
        interaction: dict[str, Any] = {}
        success = False
        try:
            async with httpx.AsyncClient(timeout=settings.rag_rerank_timeout_seconds) as client:
                response = await client.post(
                    INTERACTIONS_URL,
                    headers={"x-goog-api-key": settings.gemini_api_key.get_secret_value()},
                    json=payload,
                )
                response.raise_for_status()
                body = response.json()
            if not isinstance(body, dict):
                raise ValueError("Reranker returned an invalid interaction")
            interaction = body
            output = "".join(
                part["text"] for step in interaction["steps"]
                if step.get("type") == "model_output"
                for part in step["content"] if part.get("type") == "text"
            )
            ranking = json.loads(output)["ranking"]
            if (not isinstance(ranking, list) or len(ranking) != len(ids)
                or any(type(item) is not int for item in ranking) or set(ranking) != set(ids)):
                raise ValueError("Reranker omitted or duplicated candidates")
            logger.info(
                "rag reranker duration_seconds=%.3f outcome=success retried=%s",
                perf_counter() - started, attempt > 0,
            )
            logger.debug("rag llm_ranking=%s", ranking)
            success = True
            return ranking
        except Exception as error:
            status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
            outcome = (
                "rate_limited" if status == 429 else
                "timeout" if isinstance(error, (httpx.TimeoutException, TimeoutError)) else
                "failed"
            )
            logger.warning(
                "rag reranker duration_seconds=%.3f outcome=%s retried=%s will_retry=%s error=%s status=%s",
                perf_counter() - started, outcome, attempt > 0, attempt == 0,
                type(error).__name__, status,
            )
        finally:
            if company_id is not None and user_id is not None:
                usage = interaction.get("usage") or {}
                if not isinstance(usage, dict):
                    usage = {}

                def token(key: str) -> int | None:
                    value = usage.get(key)
                    return value if type(value) is int and value >= 0 else None

                await record_usage(UsageRecord(
                    request_id=request_id, company_id=company_id, user_id=user_id,
                    task_type="policy_rerank", level="strong", provider="gemini",
                    model_name=interaction.get("model") if isinstance(interaction.get("model"), str) else None,
                    routing_reason="Optional Gemini policy rerank",
                    input_tokens=token("total_input_tokens"),
                    output_tokens=token("total_output_tokens"),
                    total_tokens=token("total_tokens"), cost_estimate=None,
                    response_ms=max(0, round((perf_counter() - started) * 1000)),
                    success=success, fallback_used=False, fallback_reason=None,
                ))
    return None
