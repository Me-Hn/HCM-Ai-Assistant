"""Offline checks for the optional Gemini reranker."""

import asyncio
import logging

import httpx
from pydantic import SecretStr
import pytest

from app.config import get_settings
import app.policies.rerank as reranker
from app.cache.memory import MemoryCache


def test_reranker_timeout_retries_then_preserves_bm25_order(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "rag_llm_rerank", True)
    monkeypatch.setattr(settings, "rag_rerank_timeout_seconds", 10.0)
    monkeypatch.setattr(settings, "tool_timeout_seconds", 35.0)
    timeouts: list[float] = []

    class TimeoutClient:
        def __init__(self, *, timeout: float) -> None:
            timeouts.append(timeout)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            raise httpx.ReadTimeout("test timeout")

    monkeypatch.setattr(reranker.httpx, "AsyncClient", TimeoutClient)
    candidates = [
        {"chunk_id": 2, "text": "best BM25 match"},
        {"chunk_id": 1, "text": "second BM25 match"},
    ]

    with caplog.at_level(logging.WARNING, logger=reranker.__name__):
        result = asyncio.run(reranker.rerank("policy question", candidates))

    assert result is candidates
    assert timeouts == [10.0, 10.0]
    calls = [record.message for record in caplog.records if "rag reranker duration_seconds=" in record.message]
    assert len(calls) == 2
    assert all("outcome=timeout" in call for call in calls)
    assert "retried=False will_retry=True" in calls[0]
    assert "retried=True will_retry=False" in calls[1]


def test_reranker_retries_rate_limit_and_uses_successful_ranking(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "rag_llm_rerank", True)
    monkeypatch.setattr(settings, "rag_rerank_timeout_seconds", 10.0)
    monkeypatch.setattr(settings, "tool_timeout_seconds", 35.0)
    attempts = 0
    real_client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, request=request)
        return httpx.Response(200, request=request, json={"steps": [
            {"type": "model_output", "content": [
                {"type": "text", "text": '{"ranking": [1, 2]}'},
            ]},
        ]})

    def client(*, timeout: float) -> httpx.AsyncClient:
        assert timeout == 10.0
        return real_client(timeout=timeout, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(reranker.httpx, "AsyncClient", client)
    candidates = [
        {"chunk_id": 2, "text": "first BM25 match"},
        {"chunk_id": 1, "text": "second BM25 match"},
    ]

    with caplog.at_level(logging.INFO, logger=reranker.__name__):
        result = asyncio.run(reranker.rerank("policy question", candidates))

    assert [item["chunk_id"] for item in result] == [1, 2]
    assert attempts == 2
    calls = [record.message for record in caplog.records if "rag reranker duration_seconds=" in record.message]
    assert len(calls) == 2
    assert "outcome=rate_limited retried=False will_retry=True" in calls[0]
    assert "outcome=success retried=True" in calls[1]


def test_reranker_records_gemini_usage_once_for_a_cached_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "rag_llm_rerank", True)
    monkeypatch.setattr(settings, "rag_rerank_timeout_seconds", 10.0)
    monkeypatch.setattr(settings, "tool_timeout_seconds", 35.0)
    monkeypatch.setattr(reranker, "_RERANK_CACHE", MemoryCache(
        ttl_seconds=100, max_entries=10, max_bytes=100_000,
    ))
    records = []

    async def record(item):
        records.append(item)

    monkeypatch.setattr(reranker, "record_usage", record)
    real_client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, json={
            "model": "gemini-revision", "usage": {
                "total_input_tokens": 42, "total_output_tokens": 6, "total_tokens": 48,
            },
            "steps": [{"type": "model_output", "content": [
                {"type": "text", "text": '{"ranking": [2, 1]}'},
            ]}],
        })

    monkeypatch.setattr(reranker.httpx, "AsyncClient", lambda *, timeout: real_client(
        timeout=timeout, transport=httpx.MockTransport(respond),
    ))
    candidates = [{"chunk_id": 1, "text": "first"}, {"chunk_id": 2, "text": "second"}]
    for _ in range(2):
        assert [item["chunk_id"] for item in asyncio.run(reranker.rerank(
            "distinct policy question", candidates, tenant_id="company-a", user_id="employee-a",
        ))] == [2, 1]
    assert len(records) == 1
    row = records[0]
    assert (row.company_id, row.provider, row.model_name) == ("company-a", "gemini", "gemini-revision")
    assert (row.input_tokens, row.output_tokens, row.total_tokens) == (42, 6, 48)
