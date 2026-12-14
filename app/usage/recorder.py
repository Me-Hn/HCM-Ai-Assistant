"""Persist sanitized metadata for every model call attempt."""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import psycopg

from app.config import get_settings


@dataclass(frozen=True)
class UsageRecord:
    request_id: UUID
    company_id: str
    user_id: str
    task_type: str
    level: str
    provider: str
    model_name: str | None
    routing_reason: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cost_estimate: Decimal | None
    response_ms: int
    success: bool
    fallback_used: bool
    fallback_reason: str | None
    complexity: str | None = None
    classification_reason: str | None = None
    selected_tier: str | None = None
    provider_status: str | None = None


async def record_usage(record: UsageRecord) -> None:
    """Insert only allowlisted fields; prompts and answers never enter this API."""

    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, connect_timeout=5,
    ) as connection:
        await connection.execute(
            """
            INSERT INTO usage_records (
                request_id, company_id, user_id, task_type, level, provider,
                model_name, routing_reason, input_tokens, output_tokens,
                total_tokens, cost_estimate, response_ms, success,
                fallback_used, fallback_reason, complexity, classification_reason,
                selected_tier, provider_status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                record.request_id, record.company_id, record.user_id,
                record.task_type, record.level, record.provider,
                record.model_name, record.routing_reason, record.input_tokens,
                record.output_tokens, record.total_tokens, record.cost_estimate,
                record.response_ms, record.success, record.fallback_used,
                record.fallback_reason,
                record.complexity, record.classification_reason,
                record.selected_tier, record.provider_status,
            ),
        )
