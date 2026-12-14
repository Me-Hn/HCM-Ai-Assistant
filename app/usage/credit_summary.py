"""Read-only Product Owner summaries derived from the existing credit ledger."""

from collections import defaultdict
from datetime import date
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.connectors import get_credit_connector
from app.connectors.base import CompanyRecord, LedgerEntry


def _snapshot() -> tuple[list[CompanyRecord], dict[str, list[dict]], list[LedgerEntry]]:
    connector = get_credit_connector()
    with connector.transaction():
        companies = connector.list_companies()
        employees = {
            company["id"]: [
                person for person in connector.list_company_employees(company["id"])
                if person["role"] == "employee"
            ]
            for company in companies
        }
        entries = connector.get_ledger_entries()
    return companies, employees, entries


def _charges(
    entries: list[LedgerEntry], employees: dict[str, list[dict]],
    date_from: date | None, date_to: date | None,
) -> list[LedgerEntry]:
    employee_ids = {
        company_id: {person["id"] for person in people}
        for company_id, people in employees.items()
    }
    charges_by_id = {entry["id"]: entry for entry in entries if entry["type"] == "charged"}
    refunded = {
        original["id"]
        for entry in entries if entry["type"] == "refunded"
        if (original := charges_by_id.get(entry.get("charge_id", ""))) is not None
        and entry["company_id"] == original["company_id"]
        and entry["user_id"] == original["user_id"]
        and entry["amount"] == original["amount"]
    }
    return [
        entry for entry in entries
        if entry["type"] == "charged"
        and entry["id"] not in refunded
        and entry["user_id"] in employee_ids.get(entry["company_id"], set())
        and (date_from is None or entry["time"][:10] >= date_from.isoformat())
        and (date_to is None or entry["time"][:10] <= date_to.isoformat())
    ]


def company_credit_usage(
    *, company_id: str | None = None,
    date_from: date | None = None, date_to: date | None = None,
) -> list[dict]:
    companies, employees, entries = _snapshot()
    totals: dict[str, dict[str, int]] = defaultdict(lambda: {"credits_used": 0, "operations": 0})
    for entry in _charges(entries, employees, date_from, date_to):
        total = totals[entry["company_id"]]
        total["credits_used"] += entry["amount"]
        total["operations"] += 1
    rows = [
        {
            "company_id": company["id"], "company_name": company["name"],
            "employee_count": len(employees[company["id"]]),
            **totals[company["id"]],
        }
        for company in companies if company_id is None or company["id"] == company_id
    ]
    return sorted(rows, key=lambda row: (-row["credits_used"], row["company_name"]))


async def company_employee_credit_usage(
    company_id: str, *, date_from: date | None = None, date_to: date | None = None,
) -> dict | None:
    companies, employees, entries = _snapshot()
    company = next((item for item in companies if item["id"] == company_id), None)
    if company is None:
        return None
    people = {person["id"]: {
        "employee_id": person["id"], "employee_name": person["name"],
        "credits_used": 0, "operations": 0, "model_usage": [],
    } for person in employees[company_id]}
    charges = [entry for entry in _charges(entries, employees, date_from, date_to)
               if entry["company_id"] == company_id]
    request_ids: list[UUID] = []
    for entry in charges:
        person = people[entry["user_id"]]
        person["credits_used"] += entry["amount"]
        person["operations"] += 1
        try:
            request_ids.append(UUID(entry["request_id"]))
        except (ValueError, KeyError):
            pass  # Older ledger rows may not have a UUID usable for model correlation.

    if request_ids:
        async with await psycopg.AsyncConnection.connect(
            get_settings().database_url, row_factory=dict_row,
        ) as connection:
            models = await (await connection.execute(
                """SELECT user_id, provider, model_name, COUNT(*) AS calls,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens
                    FROM usage_records
                    WHERE company_id = %s AND request_id = ANY(%s::uuid[])
                        AND user_id = ANY(%s::text[])
                    GROUP BY user_id, provider, model_name
                    ORDER BY user_id, calls DESC, provider, model_name""",
                (company_id, request_ids, list(people)),
            )).fetchall()
        for model in models:
            if model["user_id"] in people:
                people[model["user_id"]]["model_usage"].append({
                    key: model[key] for key in (
                        "provider", "model_name", "calls", "input_tokens", "output_tokens"
                    )
                })

    rows = sorted(people.values(), key=lambda row: (-row["credits_used"], row["employee_name"]))
    return {
        "company_id": company_id, "company_name": company["name"],
        "credits_used": sum(row["credits_used"] for row in rows),
        "operations": sum(row["operations"] for row in rows),
        "employees": rows,
    }
