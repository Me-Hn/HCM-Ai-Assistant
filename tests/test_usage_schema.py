"""Database invariants for model settings and provider usage."""

from uuid import uuid4

import psycopg
import pytest

from app.config import get_settings
from scripts.migrate import main as migrate


def test_usage_records_are_append_only() -> None:
    with psycopg.connect(get_settings().database_url, autocommit=True) as connection:
        record_id = connection.execute(
            """
            INSERT INTO usage_records
                (request_id, company_id, user_id, task_type, level, provider,
                 routing_reason, response_ms, success)
            VALUES (%s, 'schema-test', 'schema-test', 'policy_question',
                    'light', 'test', 'schema test', 0, false)
            RETURNING id
            """,
            (uuid4(),),
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            connection.execute(
                "UPDATE usage_records SET success = true WHERE id = %s", (record_id,)
            )
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            connection.execute("DELETE FROM usage_records WHERE id = %s", (record_id,))


def test_qwen_activates_only_after_base_url_is_configured(monkeypatch):
    database_url = get_settings().database_url
    with psycopg.connect(database_url, autocommit=True) as connection:
        previous = connection.execute(
            "SELECT id FROM model_settings WHERE level = 'light' AND active"
        ).fetchone()
        connection.execute("UPDATE model_settings SET active = false WHERE level = 'light'")
    try:
        monkeypatch.setenv("GROQ_API_KEY", "")
        monkeypatch.setenv("QWEN3_BASE_URL", "")
        assert migrate() == 0
        with psycopg.connect(database_url) as connection:
            assert connection.execute(
                "SELECT id FROM model_settings WHERE level = 'light' AND active"
            ).fetchone() is None

        monkeypatch.setenv("QWEN3_BASE_URL", "http://qwen.test/v1")
        assert migrate() == 0
        with psycopg.connect(database_url) as connection:
            assert connection.execute(
                "SELECT provider FROM model_settings WHERE level = 'light' AND active"
            ).fetchone()[0] == "qwen"
    finally:
        with psycopg.connect(database_url, autocommit=True) as connection:
            connection.execute("UPDATE model_settings SET active = false WHERE level = 'light'")
            if previous:
                connection.execute(
                    "UPDATE model_settings SET active = true WHERE id = %s", (previous[0],)
                )
