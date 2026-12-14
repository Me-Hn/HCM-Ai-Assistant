"""Company routing decisions use one snapshot and safe provider fallback."""

import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from app.routing import llm_client
from app.routing.complexity import classify_complexity
from app.routing.router import CompanySetting, ModelSetting


def model(tier: str, provider: str, name: str, max_tier: str | None = None) -> ModelSetting:
    connection_id = {"simple": 1, "medium": 2, "complex": 3, "fallback": 4}[tier]
    return ModelSetting(connection_id, tier, provider, name, None, None, "mock-key", max_tier, True)


def snapshot() -> tuple[dict[str, ModelSetting], CompanySetting]:
    return ({
        "simple": model("simple", "groq", "a-simple"),
        "medium": model("medium", "gemini", "a-medium"),
        "complex": model("complex", "gemini", "a-complex"),
        "fallback": model("fallback", "groq", "a-fallback", "complex"),
    }, CompanySetting(True, True, True))


def test_classifier_uses_work_requested_instead_of_length():
    assert classify_complexity("What is the sick leave allowance under the policy for an employee who has been here since last year and works in the main office?" + " Please give the exact number of days." * 10).complexity == "simple"
    assert classify_complexity("Analyze the impact step by step.").complexity == "complex"
    assert classify_complexity("Compare sick and annual leave.").complexity == "medium"


def test_gemini_routing_reserves_enough_output_tokens(monkeypatch):
    def respond(request):
        payload = json.loads(request.content)
        assert payload["generation_config"]["max_output_tokens"] >= 1024
        return httpx.Response(200, json={
            "status": "completed", "model": "gemini-test",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "OK"}]}],
            "usage": {"total_input_tokens": 5, "total_output_tokens": 2, "total_tokens": 7},
        })

    original_client = httpx.AsyncClient
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(llm_client.httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=transport, **kwargs,
    ))
    reply = asyncio.run(llm_client._gemini_chat(
        [{"role": "user", "content": "Compare sick and annual leave."}],
        "gemini-test", api_key="mock-key",
    ))
    assert reply.text == "OK"
    assert reply.total_tokens == 7


@pytest.mark.parametrize("question,expected", [
    ("What is sick leave?", "a-simple"),
    ("Compare sick and annual leave.", "a-medium"),
    ("Analyze the impact step by step.", "a-complex"),
])
def test_same_task_type_routes_by_complexity(monkeypatch, question, expected):
    records = []
    async def chat(_messages, setting):
        return llm_client.ModelReply("answer", setting.model_name, 3, 2, 5)
    async def record(item):
        records.append(item)
    monkeypatch.setattr(llm_client, "_chat", chat)
    monkeypatch.setattr(llm_client, "record_usage", record)
    result = asyncio.run(llm_client.call_with_routing(
        uuid4(), "company-a", "user-a", "policy_question",
        [{"role": "user", "content": question}], True,
        company_assignments=snapshot(), question=question,
    ))
    assert result.model_name == expected
    assert records[0].model_name == expected
    assert records[0].complexity in {"simple", "medium", "complex"}


@pytest.mark.parametrize("failure", [
    httpx.TimeoutException("timeout"),
    httpx.HTTPStatusError("rate limited", request=httpx.Request("POST", "https://example.test"),
                           response=httpx.Response(429)),
    httpx.HTTPStatusError("unavailable", request=httpx.Request("POST", "https://example.test"),
                           response=httpx.Response(503)),
])
def test_provider_failure_uses_one_fallback(monkeypatch, failure):
    records = []
    calls = []
    async def chat(_messages, setting):
        calls.append(setting.model_name)
        if setting.level != "fallback":
            raise failure
        return llm_client.ModelReply("answer", "actual-fallback", 4, 3, 7)
    async def record(item):
        records.append(item)
    async def no_wait(_):
        pass
    monkeypatch.setattr(llm_client, "_chat", chat)
    monkeypatch.setattr(llm_client, "record_usage", record)
    monkeypatch.setattr(llm_client.asyncio, "sleep", no_wait)
    result = asyncio.run(llm_client.call_with_routing(
        uuid4(), "company-a", "user-a", "policy_question",
        [{"role": "user", "content": "What is sick leave?"}], True,
        company_assignments=snapshot(),
    ))
    assert result.model_name == "actual-fallback"
    assert calls[-1] == "a-fallback"
    assert len(calls) <= 3
    assert records[-1].fallback_used and records[-1].success
    assert records[-1].model_name == "actual-fallback"


def test_fallback_capability_and_business_error(monkeypatch):
    models, company = snapshot()
    models["fallback"] = model("fallback", "groq", "weak", "simple")
    calls = []
    records = []
    async def fail(_messages, setting):
        calls.append(setting.model_name)
        raise httpx.TimeoutException("timeout")
    async def record(item):
        records.append(item)
    async def no_wait(_):
        pass
    monkeypatch.setattr(llm_client, "_chat", fail)
    monkeypatch.setattr(llm_client, "record_usage", record)
    monkeypatch.setattr(llm_client.asyncio, "sleep", no_wait)
    with pytest.raises(llm_client.ModelCallError, match="not allowed"):
        asyncio.run(llm_client.call_with_routing(
            uuid4(), "company-a", "user-a", "policy_question",
            [{"role": "user", "content": "Analyze the impact step by step."}], True,
            company_assignments=(models, company),
        ))
    assert "weak" not in calls
    calls.clear()
    async def response(_messages, setting):
        calls.append(setting.model_name)
        return llm_client.ModelReply("answer", "actual", 1, 1, 2)
    monkeypatch.setattr(llm_client, "_chat", response)
    with pytest.raises(llm_client.ModelCallError):
        asyncio.run(llm_client.call_with_routing(
            uuid4(), "company-a", "user-a", "policy_question",
            [{"role": "user", "content": "What is sick leave?"}], True,
            company_assignments=(models, company),
            validate_response=lambda _: (_ for _ in ()).throw(ValueError("business validation")),
        ))
    assert calls == ["a-simple"]


def test_invalid_provider_key_falls_back_without_retry(monkeypatch):
    records = []
    calls = []
    async def chat(_messages, setting):
        calls.append(setting.level)
        if setting.level != "fallback":
            raise httpx.HTTPStatusError(
                "unauthorized", request=httpx.Request("POST", "https://example.test"),
                response=httpx.Response(401),
            )
        return llm_client.ModelReply("answer", "fallback-model", None, None, None)
    async def record(item):
        records.append(item)
    monkeypatch.setattr(llm_client, "_chat", chat)
    monkeypatch.setattr(llm_client, "record_usage", record)
    assert asyncio.run(llm_client.call_with_routing(
        uuid4(), "company-a", "user-a", "policy_question",
        [{"role": "user", "content": "What is sick leave?"}], True,
        company_assignments=snapshot(),
    )).model_name == "fallback-model"
    assert calls == ["simple", "fallback"]
    assert records[-1].fallback_reason == "provider_authentication"


def test_invalid_credential_does_not_retry_same_connection_as_fallback(monkeypatch):
    models, company = snapshot()
    models["fallback"] = ModelSetting(
        models["simple"].id, "fallback", "groq", "backup-model", None, None,
        "mock-key", "complex", True,
    )
    calls = []
    async def fail(_messages, setting):
        calls.append(setting.level)
        raise httpx.HTTPStatusError(
            "unauthorized", request=httpx.Request("POST", "https://example.test"),
            response=httpx.Response(401),
        )
    async def record(_item):
        pass
    monkeypatch.setattr(llm_client, "_chat", fail)
    monkeypatch.setattr(llm_client, "record_usage", record)
    with pytest.raises(llm_client.ModelCallError, match="failed provider connection"):
        asyncio.run(llm_client.call_with_routing(
            uuid4(), "company-a", "user-a", "policy_question",
            [{"role": "user", "content": "What is sick leave?"}], True,
            company_assignments=(models, company),
        ))
    assert calls == ["simple"]


def test_failed_fallback_stops_after_one_attempt(monkeypatch):
    calls = []
    async def fail(_messages, setting):
        calls.append(setting.level)
        raise httpx.TimeoutException("timeout")
    async def record(_item):
        pass
    async def no_wait(_):
        pass
    monkeypatch.setattr(llm_client, "_chat", fail)
    monkeypatch.setattr(llm_client, "record_usage", record)
    monkeypatch.setattr(llm_client.asyncio, "sleep", no_wait)
    with pytest.raises(llm_client.ModelCallError, match="Primary and fallback"):
        asyncio.run(llm_client.call_with_routing(
            uuid4(), "company-a", "user-a", "policy_question",
            [{"role": "user", "content": "What is sick leave?"}], True,
            company_assignments=snapshot(),
        ))
    assert calls == ["simple", "simple", "fallback"]
