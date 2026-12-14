"""Product owner views of model calls and provider cost metadata."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
import psycopg
from psycopg.rows import dict_row

from app.auth import Action, Identity, require
from app.config import get_settings
from app.connectors import get_credit_connector
from app.usage.credit_summary import company_credit_usage, company_employee_credit_usage


router = APIRouter(prefix="/owner/usage", tags=["owner usage"])
Owner = Annotated[Identity, Depends(require(Action.VIEW_PROVIDER_USAGE))]
CreditOwner = Annotated[Identity, Depends(require(Action.VIEW_CREDIT_LEDGER))]


def _with_company_names(rows: list[dict]) -> list[dict]:
    names = {company["id"]: company["name"] for company in get_credit_connector().list_companies()}
    return [{**row, "company_name": names.get(row["company_id"], row["company_id"])} for row in rows]


@router.get("/credits")
def credit_usage_by_company(
    owner: CreditOwner, response: Response, company_id: str | None = None,
    date_from: date | None = None, date_to: date | None = None,
) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="From date must be on or before to date")
    return company_credit_usage(company_id=company_id, date_from=date_from, date_to=date_to)


@router.get("/credits/{company_id}")
async def credit_usage_by_employee(
    company_id: str, owner: CreditOwner, response: Response,
    date_from: date | None = None, date_to: date | None = None,
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="From date must be on or before to date")
    result = await company_employee_credit_usage(company_id, date_from=date_from, date_to=date_to)
    if result is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return result


def _where(
    company_id: str | None, provider: str | None, model_name: str | None, level: str | None,
    task_type: str | None, date_from: date | None, date_to: date | None,
) -> tuple[str, list[object]]:
    parts = []
    values: list[object] = []
    for column, value in (
        ("company_id", company_id), ("provider", provider), ("model_name", model_name),
        ("level", level), ("task_type", task_type),
    ):
        if value is not None:
            parts.append(f"{column} = %s")
            values.append(value)
    if date_from is not None:
        parts.append("created_at >= %s")
        values.append(date_from)
    if date_to is not None:
        parts.append("created_at < %s::date + INTERVAL '1 day'")
        values.append(date_to)
    return (" WHERE " + " AND ".join(parts) if parts else ""), values


@router.get("")
async def list_usage(
    owner: Owner,
    company_id: str | None = None,
    provider: str | None = None,
    model_name: str | None = None,
    level: str | None = Query(default=None, pattern="^(light|strong|simple|medium|complex|fallback)$"),
    task_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict:
    where, values = _where(company_id, provider, model_name, level, task_type, date_from, date_to)
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        total = (await (await connection.execute(
            f"SELECT COUNT(*) AS count FROM usage_records{where}", values,
        )).fetchone())["count"]
        rows = await (await connection.execute(
            f"SELECT * FROM usage_records{where} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
            [*values, page_size, (page - 1) * page_size],
        )).fetchall()
    return {"items": _with_company_names(rows), "total": total, "page": page, "page_size": page_size}


@router.get("/summary")
async def usage_summary(
    owner: Owner,
    company_id: str | None = None,
    provider: str | None = None,
    model_name: str | None = None,
    level: str | None = Query(default=None, pattern="^(light|strong|simple|medium|complex|fallback)$"),
    task_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    where, values = _where(company_id, provider, model_name, level, task_type, date_from, date_to)
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        totals = await (await connection.execute(
            f"""SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(cost_estimate), 0) AS cost_estimate,
                COUNT(*) FILTER (WHERE level = 'light') AS light_calls,
                COUNT(*) FILTER (WHERE level = 'strong') AS strong_calls,
                COUNT(*) FILTER (WHERE input_tokens IS NULL OR output_tokens IS NULL)
                    AS unknown_token_calls,
                COUNT(*) FILTER (WHERE cost_estimate IS NULL) AS unknown_cost_calls
                FROM usage_records{where}""", values,
        )).fetchone()
        groups = await (await connection.execute(
            f"""SELECT company_id, provider, model_name, created_at::date AS day,
                COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COUNT(*) FILTER (WHERE input_tokens IS NULL OR output_tokens IS NULL)
                    AS unknown_token_calls,
                COALESCE(SUM(cost_estimate), 0) AS cost_estimate
                FROM usage_records{where}
                GROUP BY company_id, provider, model_name, created_at::date
                ORDER BY day DESC, company_id, provider, model_name""", values,
        )).fetchall()
        by_company_model = await (await connection.execute(
            f"""SELECT company_id, provider, model_name,
                COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COUNT(*) FILTER (WHERE input_tokens IS NULL OR output_tokens IS NULL)
                    AS unknown_token_calls,
                COALESCE(SUM(cost_estimate), 0) AS cost_estimate
                FROM usage_records{where}
                GROUP BY company_id, provider, model_name
                ORDER BY company_id, provider, model_name""", values,
        )).fetchall()
    return {"totals": totals, "by_model_company_day": _with_company_names(groups),
            "by_company_model": _with_company_names(by_company_model)}


@router.get("/alerts")
async def usage_alerts(owner: Owner) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        rows = await (await connection.execute(
            """SELECT * FROM usage_records WHERE NOT success OR fallback_used
                OR (level = 'strong' AND task_type IN
                    ('policy_question', 'leave_balance', 'profile_lookup', 'short_rewrite'))
                ORDER BY created_at DESC, id DESC LIMIT 100"""
        )).fetchall()
    return _with_company_names(rows)
