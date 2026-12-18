"""Usage aggregates and credit notices from recorded calls and the credit ledger."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.connectors import get_credit_connector


def dates(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    end = date_to or date.today()
    start = date_from or end - timedelta(days=6)
    if start > end:
        raise ValueError("From date must be on or before to date")
    return start, end


async def call_rows(start: date, end: date, company: str | None = None,
                    provider: str | None = None, failed_only: bool = False) -> list[dict]:
    conditions = ["created_at >= %s", "created_at < %s::date + INTERVAL '1 day'"]
    values: list[object] = [start, end]
    if company:
        conditions.append("company_id = %s")
        values.append(company)
    if provider:
        conditions.append("provider = %s")
        values.append(provider)
    if failed_only:
        conditions.append("NOT success")
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        return await (await connection.execute(
            "SELECT id, request_id, created_at, company_id, user_id, task_type, provider, model_name, "
            "input_tokens, output_tokens, total_tokens, success, fallback_used, "
            "fallback_reason, provider_status FROM usage_records WHERE "
            + " AND ".join(conditions) + " ORDER BY created_at DESC, id DESC", values,
        )).fetchall()


def credit_snapshot() -> tuple[list[dict], dict[str, list[dict]], list[dict]]:
    connector = get_credit_connector()
    with connector.transaction():
        companies = connector.list_companies()
        employees = {item["id"]: [person for person in connector.list_company_employees(item["id"])
                                   if person["role"] == "employee"] for item in companies}
        entries = connector.get_ledger_entries()
    return companies, employees, entries


def credit_totals(entries: list[dict], start: date, end: date,
                  company_id: str, employee_id: str | None = None) -> dict:
    """Read allocations and net charges from the immutable ledger; balances are separate."""
    scope = [entry for entry in entries if entry["company_id"] == company_id]
    if employee_id is not None:
        scope = [entry for entry in scope if entry["user_id"] == employee_id]
    charges = {entry["id"]: entry for entry in scope if entry["type"] == "charged"}
    refunded = {entry.get("charge_id") for entry in scope if entry["type"] == "refunded"}
    in_period = lambda entry: start.isoformat() <= entry["time"][:10] <= end.isoformat()
    allocation_type = "assigned" if employee_id is not None else "given"
    return_type = "returned_to_company" if employee_id is not None else "returned_to_owner"
    return_types = {return_type, "reclaimed"} if employee_id is not None else {return_type}
    given = sum(entry["amount"] for entry in scope if entry["type"] == allocation_type and in_period(entry)) - sum(
        entry["amount"] for entry in scope if entry["type"] in return_types and in_period(entry))
    used = sum(entry["amount"] for entry in charges.values() if entry["id"] not in refunded and in_period(entry))
    latest = max((entry for entry in scope if entry["type"] == allocation_type),
                 key=lambda entry: entry["time"], default=None)
    cycle = latest["id"] if latest else "initial"
    lifetime_given = sum(entry["amount"] for entry in scope if entry["type"] == allocation_type) - sum(
        entry["amount"] for entry in scope if entry["type"] in return_types)
    return {"given": given, "used": used, "cycle": cycle, "lifetime_given": lifetime_given}


def low_credit_level(left: int, given: int, warning_percent: Decimal,
                     critical_percent: Decimal) -> str | None:
    """Apply one threshold rule to company and employee balances."""
    if left <= 0:
        return "empty"
    if given <= 0:
        return None
    percent = Decimal(left) * 100 / Decimal(given)
    if percent <= critical_percent:
        return "critical"
    if percent <= warning_percent:
        return "warning"
    return None


async def thresholds() -> tuple[Decimal, Decimal]:
    async with await psycopg.AsyncConnection.connect(get_settings().database_url) as connection:
        row = await (await connection.execute(
            "SELECT warning_percent, critical_percent FROM usage_insight_settings WHERE id = TRUE"
        )).fetchone()
    if row is None:
        raise RuntimeError("Usage insight settings are missing")
    return row[0], row[1]


async def notify_once(company_id: str, employee_id: str | None,
                      level: str | None, cycle: str) -> bool:
    if level is None:
        return False
    async with await psycopg.AsyncConnection.connect(get_settings().database_url) as connection:
        row = await (await connection.execute(
            "INSERT INTO low_credit_notifications (company_id, employee_id, level, credit_cycle) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id",
            (company_id, employee_id, level, cycle),
        )).fetchone()
    return row is not None


def tokens(row: dict) -> int | None:
    if row["input_tokens"] is None or row["output_tokens"] is None:
        return None
    return row["total_tokens"] if row["total_tokens"] is not None else row["input_tokens"] + row["output_tokens"]


def used_for_calls(entries: list[dict], rows: list[dict], start: date, end: date,
                   company: str | None = None) -> int:
    request_ids = {str(row["request_id"]) for row in rows}
    refunded = {entry.get("charge_id") for entry in entries if entry["type"] == "refunded"}
    return sum(entry["amount"] for entry in entries
               if entry["type"] == "charged" and entry["id"] not in refunded
               and entry["request_id"] in request_ids
               and (company is None or entry["company_id"] == company)
               and start.isoformat() <= entry["time"][:10] <= end.isoformat())


def daily(rows: list[dict], field: str = "calls") -> list[dict]:
    counts = Counter(row["created_at"].date().isoformat() for row in rows)
    return [{"date": day, field: value} for day, value in sorted(counts.items())]


def spikes(rows: list[dict]) -> list[dict]:
    counts = Counter(row["created_at"].date() for row in rows)
    result = []
    for day, count in counts.items():
        others = [value for other_day, value in counts.items() if other_day != day]
        if others and sum(others) and count >= 3 * sum(others) / len(others):
            result.append({"date": day, "calls": count})
    return result
