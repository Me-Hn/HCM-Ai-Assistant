"""Provider attempts produce accurate, sanitized usage metadata."""

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.routing import llm_client
from app.routing.router import CompanySetting, ModelSetting


MODELS = {
    "light": ModelSetting(1, "light", "qwen", "light-model", Decimal("0.1"), Decimal("0.2")),
    "strong": ModelSetting(2, "strong", "gemini", "strong-model", Decimal("0.5"), Decimal("1")),
}


def setup(monkeypatch, company=None):
    records = []

    async def load(_company_id):
        return MODELS, {"company-a": company or CompanySetting()}

    async def record(item):
        records.append(item)

    async def no_wait(_seconds):
        pass

    monkeypatch.setattr(llm_client, "load_routing_settings", load)
    async def no_company_assignments(_company_id):
        return None
    monkeypatch.setattr(llm_client, "load_company_assignments", no_company_assignments)
    monkeypatch.setattr(llm_client, "record_usage", record)
    monkeypatch.setattr(llm_client.asyncio, "sleep", no_wait)
    return records


def call():
    return asyncio.run(llm_client.call_with_routing(
        uuid4(), "company-a", "employee-a", "short_rewrite",
        [{"role": "user", "content": "private question text"}], False,
    ))


def test_success_uses_reply_model_and_exact_tokens(monkeypatch):
    records = setup(monkeypatch)

    async def chat(_messages, _setting):
        return llm_client.ModelReply("answer", "provider-version-123", 23, 7, 30)

    monkeypatch.setattr(llm_client, "_chat", chat)
    assert call().text == "answer"
    assert len(records) == 1
    record = records[0]
    assert record.model_name == "provider-version-123"
    assert (record.input_tokens, record.output_tokens, record.total_tokens) == (23, 7, 30)
    assert record.cost_estimate == Decimal("0.0037")
    assert record.success
    assert "private question text" not in str(record)


def test_failure_records_each_attempt_without_guessed_tokens(monkeypatch):
    records = setup(monkeypatch)

    async def fail(_messages, _setting):
        raise llm_client.ModelCallError("provider failed")

    monkeypatch.setattr(llm_client, "_chat", fail)
    with pytest.raises(llm_client.ModelCallError):
        call()
    assert len(records) == 2
    assert all(not row.success and row.total_tokens is None for row in records)


def test_strong_fallback_is_recorded(monkeypatch):
    records = setup(monkeypatch, CompanySetting(True, True, True))
    calls = 0

    async def flaky(_messages, setting):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise llm_client.ModelCallError("light unavailable")
        assert setting.level == "strong"
        return llm_client.ModelReply("strong answer", "reply-strong", None, None, None)

    monkeypatch.setattr(llm_client, "_chat", flaky)
    assert call().text == "strong answer"
    assert len(records) == 3
    assert records[-1].fallback_used
    assert records[-1].fallback_reason == "Light failed twice"
    assert records[-1].cost_estimate is None


def test_invalid_answer_is_recorded_as_failed(monkeypatch):
    records = setup(monkeypatch)

    async def invalid(_messages, _setting):
        return llm_client.ModelReply("bad answer", "reply-model", 5, 2, 7)

    monkeypatch.setattr(llm_client, "_chat", invalid)
    with pytest.raises(llm_client.ModelCallError):
        asyncio.run(llm_client.call_with_routing(
            uuid4(), "company-a", "employee-a", "policy_question",
            [{"role": "user", "content": "private"}], True,
            validate_response=lambda _text: (_ for _ in ()).throw(ValueError("invalid")),
        ))
    assert len(records) == 2
    assert all(not row.success for row in records)
    assert all(row.model_name == "reply-model" for row in records)


def test_openai_adapter_uses_configured_base_url_and_reply_usage(monkeypatch):
    captured = {}
    monkeypatch.setattr(llm_client, "get_settings", lambda: SimpleNamespace(
        qwen3_base_url="http://qwen.test/v1/", llm_api_key=SecretStr("test-token"),
        qwen3_generation_timeout_seconds=20,
    ))

    class Client:
        def __init__(self, *, timeout):
            assert timeout == 20

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def post(self, url, *, headers, json):
            captured.update(url=url, headers=headers, payload=json)
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "model": "qwen3-host-revision", "choices": [{"message": {"content": "answer"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            })

    monkeypatch.setattr(llm_client.httpx, "AsyncClient", Client)
    reply = asyncio.run(llm_client._chat(
        [{"role": "user", "content": "question"}],
        ModelSetting(1, "light", "qwen", "configured-model", None, None),
    ))
    assert captured["url"] == "http://qwen.test/v1/chat/completions"
    assert captured["payload"]["model"] == "configured-model"
    assert captured["payload"]["reasoning_effort"] == "none"
    assert captured["headers"]["Authorization"] == "Bearer test-token"
    assert reply.model_name == "qwen3-host-revision"
    assert (reply.input_tokens, reply.output_tokens, reply.total_tokens) == (10, 4, 14)


def test_groq_uses_its_endpoint_and_key_without_qwen_settings(monkeypatch):
    captured = {}
    monkeypatch.setattr(llm_client, "get_settings", lambda: SimpleNamespace(
        groq_api_key=SecretStr("groq-test-token"),
        groq_generation_timeout_seconds=25,
        qwen3_base_url="http://qwen.test/v1",
        llm_api_key=SecretStr("qwen-test-token"),
        qwen3_generation_timeout_seconds=20,
    ))

    class Client:
        def __init__(self, *, timeout):
            assert timeout == 25

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def post(self, url, *, headers, json):
            captured.update(url=url, headers=headers, payload=json)
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "model": "openai/gpt-oss-20b",
                "choices": [{"message": {"content": "answer"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            })

    monkeypatch.setattr(llm_client.httpx, "AsyncClient", Client)
    reply = asyncio.run(llm_client._chat(
        [{"role": "user", "content": "question"}],
        ModelSetting(1, "light", "groq", "openai/gpt-oss-20b", None, None),
    ))
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer groq-test-token"
    assert captured["payload"]["model"] == "openai/gpt-oss-20b"
    assert captured["payload"]["reasoning_effort"] == "low"
    assert reply.text == "answer"


def test_groq_requires_its_own_key(monkeypatch):
    monkeypatch.setattr(llm_client, "get_settings", lambda: SimpleNamespace(
        groq_api_key=None,
    ))
    with pytest.raises(llm_client.ModelCallError, match="GROQ_API_KEY"):
        asyncio.run(llm_client._chat(
            [{"role": "user", "content": "question"}],
            ModelSetting(1, "light", "groq", "openai/gpt-oss-20b", None, None),
        ))
