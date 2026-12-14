"""The policy chat path uses Light settings and saves real provider usage."""

import asyncio
import json
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.agent import answering
from app.config import get_settings
from app.routing import llm_client


def test_policy_answer_uses_routed_light_model_and_records_usage(monkeypatch):
    request_id = uuid4()
    calls = []

    async def fake_chat(messages, setting):
        calls.append((messages, setting))
        return llm_client.ModelReply(
            json.dumps({"supported": True, "answer": "Ten days.", "source_ids": [1]}),
            "qwen3-host-version", 25, 8, 33,
        )

    monkeypatch.setattr(llm_client, "_chat", fake_chat)
    matches = [{"chunk_id": str(uuid4()), "text": "Sick leave is ten days.", "source": {
        "policy_name": "Leave", "version": 1, "page_number": 1,
    }}]
    answer = asyncio.run(answering.generate_grounded_answer(
        f"How much sick leave? {request_id}", matches,
        tenant_id="company-a", user_id="employee-a", request_id=request_id,
    ))
    assert answer.answer == "Ten days."
    assert len(calls) == 1
    assert calls[0][1].level == "light"
    assert calls[0][1].provider == "qwen"
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as connection:
        row = connection.execute(
            "SELECT * FROM usage_records WHERE request_id = %s", (request_id,),
        ).fetchone()
    assert row["task_type"] == "policy_question"
    assert row["model_name"] == "qwen3-host-version"
    assert (row["input_tokens"], row["output_tokens"], row["total_tokens"]) == (25, 8, 33)
    assert row["success"] is True
