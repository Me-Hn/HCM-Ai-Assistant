"""Offline cache behavior at each Gemini boundary."""

import asyncio
from copy import deepcopy

import pytest
from pydantic import SecretStr

from app.agent import answering
from app.cache.memory import MemoryCache
from app.config import get_settings
from app.policies import embeddings
import app.policies.rerank as rerank_module


def run(coroutine):
    return asyncio.run(coroutine)


def test_memory_cache_ttl_lru_and_byte_limit() -> None:
    now = [0.0]
    cache: MemoryCache[str] = MemoryCache(
        ttl_seconds=10, max_entries=2, max_bytes=1_000,
        clock=lambda: now[0],
    )
    calls = []

    async def create(key):
        calls.append(key)
        return key

    async def get(key):
        return await cache.get_or_create(key, lambda: create(key))

    assert run(get("a")).hit is False
    assert run(get("b")).hit is False
    assert run(get("a")).hit is True
    assert run(get("c")).hit is False  # b is least recently used
    assert run(get("b")).hit is False
    assert calls == ["a", "b", "c", "b"]
    now[0] = 11.0
    assert run(get("b")).hit is False
    assert cache.stats()["entries"] <= 2
    assert cache.stats()["bytes"] <= 1_000

    tiny: MemoryCache[str] = MemoryCache(ttl_seconds=10, max_entries=5, max_bytes=100)
    run(tiny.get_or_create("large", lambda: create("x" * 1_000)))
    assert tiny.stats()["entries"] == 0

    byte_limited: MemoryCache[str] = MemoryCache(
        ttl_seconds=10, max_entries=5, max_bytes=500,
    )
    run(byte_limited.get_or_create("a", lambda: create("x" * 100)))
    run(byte_limited.get_or_create("b", lambda: create("y" * 100)))
    assert byte_limited.stats()["entries"] == 1
    assert byte_limited.stats()["bytes"] <= 500


def test_memory_cache_single_flight_and_failure_retry() -> None:
    async def scenario():
        cache: MemoryCache[str] = MemoryCache(
            ttl_seconds=10, max_entries=5, max_bytes=10_000,
        )
        entered = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def create():
            nonlocal calls
            calls += 1
            entered.set()
            await release.wait()
            return "value"

        first = asyncio.create_task(cache.get_or_create("key", create))
        await entered.wait()
        second = asyncio.create_task(cache.get_or_create("key", create))
        await asyncio.sleep(0)
        release.set()
        one, two = await asyncio.gather(first, second)
        assert calls == 1
        assert one.value == two.value == "value"
        assert cache.stats()["coalesced"] == 1

        attempts = 0
        async def fail_once():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("provider failed")
            return "recovered"

        with pytest.raises(RuntimeError, match="provider failed"):
            await cache.get_or_create("failed", fail_once)
        assert (await cache.get_or_create("failed", fail_once)).value == "recovered"
        assert attempts == 2

    run(scenario())


def test_query_embedding_cache_batches_misses_and_isolates_tenants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache: MemoryCache[list[float]] = MemoryCache(
        ttl_seconds=100, max_entries=20, max_bytes=1_000_000,
    )
    monkeypatch.setattr(embeddings, "_QUERY_CACHE", cache)
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    batches = []

    async def provider(texts, task_type, _settings):
        batches.append((texts[:], task_type))
        return [[float(len(text))] * settings.gemini_embedding_dimensions for text in texts]

    monkeypatch.setattr(embeddings, "_request_gemini", provider)
    first = run(embeddings.embed_texts(["alpha", "beta"], input_type="question", tenant_id="a"))
    second = run(embeddings.embed_texts(["beta", "gamma"], input_type="question", tenant_id="a"))
    assert first[1] == second[0]
    assert batches == [(["alpha", "beta"], "RETRIEVAL_QUERY"), (["gamma"], "RETRIEVAL_QUERY")]
    run(embeddings.embed_texts(["alpha"], input_type="question", tenant_id="b"))
    monkeypatch.setattr(settings, "gemini_embedding_model", "new-model")
    run(embeddings.embed_texts(["alpha"], input_type="question", tenant_id="a"))
    monkeypatch.setattr(settings, "gemini_embedding_dimensions", settings.gemini_embedding_dimensions + 1)
    run(embeddings.embed_texts(["alpha"], input_type="question", tenant_id="a"))
    assert len(batches) == 5


def test_rerank_cache_keys_include_tenant_candidates_model_and_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache: MemoryCache[list[int] | None] = MemoryCache(
        ttl_seconds=100, max_entries=20, max_bytes=100_000,
    )
    monkeypatch.setattr(rerank_module, "_RERANK_CACHE", cache)
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "rag_llm_rerank", True)
    monkeypatch.setattr(settings, "tool_timeout_seconds", 35.0)
    calls = []

    async def provider(_payload, ids, _settings):
        calls.append(ids[:])
        return list(reversed(ids))

    monkeypatch.setattr(rerank_module, "_call_reranker", provider)
    candidates = [
        {"chunk_id": 1, "text": "first", "policy_id": "p", "version": 1},
        {"chunk_id": 2, "text": "second", "policy_id": "p", "version": 1},
    ]
    assert [item["chunk_id"] for item in run(rerank_module.rerank("leave?", candidates, tenant_id="a"))] == [2, 1]
    assert [item["chunk_id"] for item in run(rerank_module.rerank("leave?", candidates, tenant_id="a"))] == [2, 1]
    assert len(calls) == 1
    run(rerank_module.rerank("leave?", candidates, tenant_id="b"))
    run(rerank_module.rerank("different leave?", candidates, tenant_id="a"))
    changed = deepcopy(candidates)
    changed[0]["text"] = "changed"
    run(rerank_module.rerank("leave?", changed, tenant_id="a"))
    monkeypatch.setattr(settings, "gemini_generation_model", "new-model")
    run(rerank_module.rerank("leave?", candidates, tenant_id="a"))
    monkeypatch.setattr(rerank_module, "PROMPT", rerank_module.PROMPT + " new")
    run(rerank_module.rerank("leave?", candidates, tenant_id="a"))
    monkeypatch.setattr(rerank_module, "GENERATION_CONFIG", {"temperature": 0.2, "max_output_tokens": 160})
    run(rerank_module.rerank("leave?", candidates, tenant_id="a"))
    assert len(calls) == 7


def test_answer_cache_isolation_revision_and_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache: MemoryCache[answering.GroundedAnswer] = MemoryCache(
        ttl_seconds=100, max_entries=20, max_bytes=100_000,
    )
    monkeypatch.setattr(answering, "_ANSWER_CACHE", cache)
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    calls = []

    async def provider(_payload, _model, _count, _settings):
        calls.append(1)
        return answering.GroundedAnswer(
            supported=True, answer="Ten days.", source_ids=[1],
            provider_usage={"provider": "gemini", "total_tokens": 12},
        )

    monkeypatch.setattr(answering, "_generate_uncached", provider)
    matches = [{"chunk_id": 10, "text": "Ten days.", "source": {
        "policy_id": "p1", "policy_name": "Leave", "version": 1, "page_number": 2,
    }}]
    first = run(answering.generate_grounded_answer("Leave?", matches, tenant_id="a"))
    second = run(answering.generate_grounded_answer("Leave?", deepcopy(matches), tenant_id="a"))
    assert len(calls) == 1
    assert first.provider_usage["total_tokens"] == 12
    assert second.provider_usage == {}
    run(answering.generate_grounded_answer("Leave?", matches, tenant_id="b"))
    run(answering.generate_grounded_answer("Different leave?", matches, tenant_id="a"))
    revised = deepcopy(matches)
    revised[0]["chunk_id"] = 11
    run(answering.generate_grounded_answer("Leave?", revised, tenant_id="a"))
    revised[0]["source"]["version"] = 2
    run(answering.generate_grounded_answer("Leave?", revised, tenant_id="a"))
    revised[0]["text"] = "Eleven days."
    run(answering.generate_grounded_answer("Leave?", revised, tenant_id="a"))
    monkeypatch.setattr(settings, "gemini_generation_model", "new-model")
    run(answering.generate_grounded_answer("Leave?", matches, tenant_id="a"))
    monkeypatch.setattr(answering, "SYSTEM_INSTRUCTION", answering.SYSTEM_INSTRUCTION + " new")
    run(answering.generate_grounded_answer("Leave?", matches, tenant_id="a"))
    monkeypatch.setattr(answering, "GENERATION_CONFIG", {"max_output_tokens": 350, "temperature": 0.2})
    run(answering.generate_grounded_answer("Leave?", matches, tenant_id="a"))
    assert len(calls) == 9


def test_unsupported_answer_is_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answering, "_ANSWER_CACHE", MemoryCache(
        ttl_seconds=100, max_entries=10, max_bytes=100_000,
    ))
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("test-key"))
    calls = []

    async def unsupported(*_args):
        calls.append(1)
        return answering.GroundedAnswer(supported=False, answer="", source_ids=[])

    monkeypatch.setattr(answering, "_generate_uncached", unsupported)
    matches = [{"text": "No relevant policy.", "source": {
        "policy_name": "Leave", "version": 1, "page_number": 1,
    }}]
    run(answering.generate_grounded_answer("Unrelated?", matches, tenant_id="a"))
    run(answering.generate_grounded_answer("Unrelated?", matches, tenant_id="a"))
    assert len(calls) == 2
