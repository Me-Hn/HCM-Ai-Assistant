"""Role scoped usage insights for product owners and credit managers."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response

from app.auth import Action, Identity, Role, require
from app.usage.insights import (
    call_rows, credit_snapshot, credit_totals, daily, dates,
    low_credit_level, notify_once, spikes, thresholds, tokens, used_for_calls,
)

router = APIRouter(prefix="/usage", tags=["usage insights"])
Admin = Annotated[Identity, Depends(require(Action.VIEW_PROVIDER_USAGE))]
Manager = Annotated[Identity, Depends(require(Action.VIEW_COMPANY_USAGE))]
Viewer = Annotated[Identity, Depends(require(Action.VIEW_OWN_DATA))]


@router.get("/overview")
async def credit_overview(user: Viewer, response: Response,
                          company_id: str | None = None) -> dict:
    """Current balances and lifetime net usage, scoped to the verified role."""
    response.headers["Cache-Control"] = "no-store"
    companies, employees, entries = credit_snapshot()
    warning, critical = await thresholds()
    end = date.today()

    def person_row(person: dict, cid: str) -> dict:
        total = credit_totals(entries, date.min, end, cid, person["id"])
        left = person["credit_balance"]
        return {"id": person["id"], "name": person["name"],
                "credits_left": left, "credits_given": total["given"],
                "credits_used": total["used"],
                "level": low_credit_level(left, total["lifetime_given"], warning, critical)}

    if user.role is Role.EMPLOYEE:
        person = next((item for item in employees.get(user.company_id, [])
                       if item["id"] == user.user_id), None)
        if person is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        return {"role": "employee", "employee": person_row(person, user.company_id)}

    if user.role is Role.CREDIT_MANAGER:
        company = next((item for item in companies if item["id"] == user.company_id), None)
        if company is None:
            raise HTTPException(status_code=404, detail="Company not found")
        total = credit_totals(entries, date.min, end, user.company_id)
        left = company["credit_pool"] + sum(item["credit_balance"] for item in employees[user.company_id])
        return {"role": "credit_manager", "company": {
            "id": company["id"], "name": company["name"], "pool": company["credit_pool"],
            "credits_left": left, "credits_given": total["given"],
            "credits_used": total["used"],
            "level": low_credit_level(left, total["lifetime_given"], warning, critical)},
            "employees": [person_row(item, user.company_id) for item in employees[user.company_id]]}

    if user.role is not Role.PRODUCT_OWNER:
        raise HTTPException(status_code=403, detail="Access denied")
    if company_id and not any(item["id"] == company_id for item in companies):
        raise HTTPException(status_code=404, detail="Company not found")
    rows = []
    for company in companies:
        cid = company["id"]
        total = credit_totals(entries, date.min, end, cid)
        left = company["credit_pool"] + sum(item["credit_balance"] for item in employees[cid])
        rows.append({"id": cid, "name": company["name"], "pool": company["credit_pool"],
                     "credits_left": left, "credits_given": total["given"],
                     "credits_used": total["used"], "employee_count": len(employees[cid]),
                     "level": low_credit_level(left, total["lifetime_given"], warning, critical)})
    return {"role": "product_owner", "companies": rows,
            "employees": [person_row(item, company_id) for item in employees[company_id]]
            if company_id else []}


@router.get("/credit-summary")
async def credit_summary(user: Viewer, response: Response, company_id: str | None = None) -> dict:
    """Return role-scoped balance and ledger aggregates for My Credits."""
    response.headers["Cache-Control"] = "no-store"
    companies, employees, entries = credit_snapshot()
    if user.role is Role.EMPLOYEE:
        if company_id and company_id != user.company_id:
            raise HTTPException(status_code=403, detail="Access denied")
        person = next((item for item in employees.get(user.company_id, [])
                       if item["id"] == user.user_id), None)
        if person is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        available = person["credit_balance"]
        employee_available = 0
        held = available
        scoped = [entry for entry in entries if entry["company_id"] == user.company_id
                  and entry["user_id"] == user.user_id]
    elif user.role is Role.CREDIT_MANAGER:
        if company_id and company_id != user.company_id:
            raise HTTPException(status_code=403, detail="Access denied")
        company = next((item for item in companies if item["id"] == user.company_id), None)
        if company is None:
            raise HTTPException(status_code=404, detail="Company not found")
        available = company["credit_pool"]
        employee_available = sum(person["credit_balance"] for person in employees[user.company_id])
        held = available + employee_available
        scoped = [entry for entry in entries if entry["company_id"] == user.company_id]
    elif user.role is Role.PRODUCT_OWNER:
        selected = next((item for item in companies if item["id"] == company_id), None) if company_id else None
        if company_id and selected is None:
            raise HTTPException(status_code=404, detail="Company not found")
        scoped_companies = [selected] if selected else companies
        company_ids = {item["id"] for item in scoped_companies}
        available = sum(item["credit_pool"] for item in scoped_companies)
        employee_available = sum(person["credit_balance"] for cid in company_ids
                                 for person in employees[cid])
        held = available + employee_available
        scoped = [entry for entry in entries if entry["company_id"] in company_ids]
    else:
        raise HTTPException(status_code=403, detail="Access denied")

    refunded = {entry.get("charge_id") for entry in scoped if entry["type"] == "refunded"}
    charges = [entry for entry in scoped if entry["type"] == "charged"
               and entry["id"] not in refunded]
    consumed = sum(entry["amount"] for entry in charges)
    assigned = held + consumed
    allocation_type = "assigned" if user.role is Role.EMPLOYEE else "given"
    return_type = "returned_to_company" if user.role is Role.EMPLOYEE else "returned_to_owner"
    return_types = {return_type, "reclaimed"} if user.role is Role.EMPLOYEE else {return_type}
    recorded_allocations = sum(entry["amount"] for entry in scoped if entry["type"] == allocation_type) - sum(
        entry["amount"] for entry in scoped if entry["type"] in return_types)
    today = date.today()
    daily_dates = [(today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    month_keys = []
    for offset in range(5, -1, -1):
        year, month_index = divmod(today.year * 12 + today.month - 1 - offset, 12)
        month_keys.append(f"{year:04d}-{month_index + 1:02d}")
    daily = [{"date": day, "credits_used": sum(entry["amount"] for entry in charges
              if entry["time"].startswith(day))} for day in daily_dates]
    monthly = [{"month": month, "credits_used": sum(entry["amount"] for entry in charges
                if entry["time"].startswith(month))} for month in month_keys]
    return {"role": user.role.value, "assigned": assigned, "available": available,
            "employee_available": employee_available, "recorded_allocations": recorded_allocations,
            "scope_company_id": company_id if user.role is Role.PRODUCT_OWNER else user.company_id,
            "consumed": consumed, "daily": daily, "monthly": monthly}


def _range(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    try:
        return dates(date_from, date_to)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _names() -> dict[str, str]:
    return {item["id"]: item["name"] for item in credit_snapshot()[0]}


def _common(rows: list[dict], start: date, end: date) -> dict:
    names = _names()
    return {"date_from": start, "date_to": end, "company_names": names,
            "calls": len(rows), "failed_calls": sum(not row["success"] for row in rows),
            "total_tokens": sum(value for row in rows if (value := tokens(row)) is not None),
            "missing_token_calls": sum(tokens(row) is None for row in rows)}


@router.get("/admin/summary")
async def admin_summary(user: Admin, date_from: date | None = None, date_to: date | None = None,
                        company: str | None = None, provider: str | None = None,
                        failed_only: bool = False) -> dict:
    start, end = _range(date_from, date_to)
    rows = await call_rows(start, end, company, provider, failed_only)
    duration = (end - start).days + 1
    previous = await call_rows(start - timedelta(days=duration), start - timedelta(days=1),
                               company, provider, failed_only)
    _, _, entries = credit_snapshot()
    credits_used = used_for_calls(entries, rows, start, end, company)
    previous_used = used_for_calls(entries, previous, start - timedelta(days=duration),
                                   start - timedelta(days=1), company)
    return {**_common(rows, start, end), "credits_used": credits_used,
            "previous": {**_common(previous, start - timedelta(days=duration),
                                    start - timedelta(days=1)), "credits_used": previous_used}}


@router.get("/admin/timeseries")
async def admin_timeseries(user: Admin, date_from: date | None = None, date_to: date | None = None,
                           company: str | None = None, provider: str | None = None,
                           failed_only: bool = False) -> list[dict]:
    start, end = _range(date_from, date_to)
    return daily(await call_rows(start, end, company, provider, failed_only))


@router.get("/admin/top-companies")
async def top_companies(user: Admin, date_from: date | None = None, date_to: date | None = None,
                        company: str | None = None, provider: str | None = None,
                        failed_only: bool = False) -> list[dict]:
    start, end = _range(date_from, date_to)
    counts = Counter(row["company_id"] for row in await call_rows(start, end, company, provider, failed_only))
    names = _names()
    return [{"company_id": cid, "company_name": names.get(cid, cid), "calls": count}
            for cid, count in counts.most_common(5)]


@router.get("/admin/failures")
async def failures(user: Admin, date_from: date | None = None, date_to: date | None = None,
                   company: str | None = None, provider: str | None = None,
                   failed_only: bool = False) -> list[dict]:
    start, end = _range(date_from, date_to)
    counts = Counter((row["provider_status"] or row["fallback_reason"] or "Unknown reason")
                     for row in await call_rows(start, end, company, provider, failed_only)
                     if not row["success"])
    return [{"reason": reason, "calls": count} for reason, count in counts.most_common()]


@router.get("/admin/providers")
async def providers(user: Admin, date_from: date | None = None, date_to: date | None = None,
                    company: str | None = None, provider: str | None = None,
                    failed_only: bool = False) -> list[dict]:
    start, end = _range(date_from, date_to)
    counts = Counter(row["provider"] for row in await call_rows(start, end, company, provider, failed_only))
    return [{"provider": name, "calls": count} for name, count in counts.most_common()]


@router.get("/admin/fallbacks")
async def fallbacks(user: Admin, date_from: date | None = None, date_to: date | None = None,
                    company: str | None = None, provider: str | None = None,
                    failed_only: bool = False) -> dict:
    start, end = _range(date_from, date_to)
    rows = [row for row in await call_rows(start, end, company, provider, failed_only) if row["fallback_used"]]
    return {"count": len(rows), "reasons": [{"reason": reason, "calls": count}
            for reason, count in Counter(row["fallback_reason"] or "Unknown reason" for row in rows).most_common()]}


@router.get("/admin/alerts")
async def alerts(user: Admin, date_from: date | None = None, date_to: date | None = None,
                 company: str | None = None, provider: str | None = None,
                 failed_only: bool = False) -> list[dict]:
    start, end = _range(date_from, date_to)
    rows = await call_rows(start, end, company, provider, failed_only)
    companies, employees, entries = credit_snapshot()
    warning, critical = await thresholds()
    result = []
    for item in companies:
        if company and item["id"] != company:
            continue
        cid = item["id"]
        left = item["credit_pool"] + sum(person["credit_balance"] for person in employees[cid])
        total = credit_totals(entries, start, end, cid)
        level = low_credit_level(left, total["lifetime_given"], warning, critical)
        if level:
            result.append({"type": "low_credits", "company_id": cid,
                           "company_name": item["name"], "level": level, "credits_left": left})
    names = {item["id"]: item["name"] for item in companies}
    for cid in {row["company_id"] for row in rows}:
        for spike in spikes([row for row in rows if row["company_id"] == cid]):
            result.append({"type": "spike", "company_id": cid,
                           "company_name": names.get(cid, cid), **spike})
    return result


@router.get("/admin/details")
async def details(user: Admin, date_from: date | None = None, date_to: date | None = None,
                  company: str | None = None, provider: str | None = None,
                  failed_only: bool = False) -> list[dict]:
    start, end = _range(date_from, date_to)
    rows = await call_rows(start, end, company, provider, failed_only)
    names = _names()
    _, _, entries = credit_snapshot()
    grouped: dict[str, dict] = {}
    for row in rows:
        cid = row["company_id"]
        group = grouped.setdefault(cid, {"company_id": cid, "company_name": names.get(cid, cid),
                                         "calls": 0, "tokens": 0, "failed": 0, "models": {}})
        group["calls"] += 1
        group["tokens"] += tokens(row) or 0
        group["failed"] += not row["success"]
        key = (row["provider"], row["model_name"])
        model = group["models"].setdefault(key, {"provider": key[0], "model_name": key[1],
                                                "calls": 0, "tokens": 0, "failed": 0,
                                                "missing_token_calls": 0})
        model["calls"] += 1
        model["tokens"] += tokens(row) or 0
        model["failed"] += not row["success"]
        model["missing_token_calls"] += tokens(row) is None
        if tokens(row) is None:
            model.setdefault("missing_calls", []).append({"id": row["id"],
                "date": row["created_at"].date(), "failed": not row["success"]})
    for group in grouped.values():
        company_rows = [row for row in rows if row["company_id"] == group["company_id"]]
        group["credits"] = used_for_calls(entries, company_rows, start, end, group["company_id"])
        for model in group["models"].values():
            model_rows = [row for row in company_rows if row["provider"] == model["provider"]
                          and row["model_name"] == model["model_name"]]
            model["credits"] = used_for_calls(entries, model_rows, start, end, group["company_id"])
    return [{**group, "models": list(group["models"].values())} for group in grouped.values()]


@router.get("/company/credits")
async def company_credits(user: Manager, response: Response, date_from: date | None = None,
                          date_to: date | None = None) -> dict:
    response.headers["Cache-Control"] = "no-store"
    start, end = _range(date_from, date_to)
    companies, employees, entries = credit_snapshot()
    item = next((item for item in companies if item["id"] == user.company_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Company not found")
    total = credit_totals(entries, start, end, user.company_id)
    left = item["credit_pool"] + sum(person["credit_balance"] for person in employees[user.company_id])
    warning, critical = await thresholds()
    level = low_credit_level(left, total["lifetime_given"], warning, critical)
    new_notification = await notify_once(user.company_id, None, level, total["cycle"])
    company_calls = await call_rows(start, end, user.company_id)
    failed = [row for row in company_calls if not row["success"]]
    refunds = [entry for entry in entries if entry["company_id"] == user.company_id
               and entry["type"] == "refunded"
               and start.isoformat() <= entry["time"][:10] <= end.isoformat()]
    return {"company_name": item["name"], "credits_given": total["given"],
            "credits_used": total["used"], "credits_left": left, "level": level,
            "new_notification": new_notification,
            "failed_actions": [{"date": row["created_at"].date(),
                                "message": "Assistant request failed"} for row in failed],
            "spike_alerts": spikes(company_calls),
            "refunds": [{"date": entry["time"][:10], "credits": entry["amount"]}
                        for entry in refunds],
            "date_from": start, "date_to": end}


@router.get("/company/employees")
async def company_employees(user: Manager, response: Response, date_from: date | None = None,
                            date_to: date | None = None) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    start, end = _range(date_from, date_to)
    _, employees, entries = credit_snapshot()
    warning, critical = await thresholds()
    result = []
    for person in employees.get(user.company_id, []):
        total = credit_totals(entries, start, end, user.company_id, person["id"])
        left = person["credit_balance"]
        level = low_credit_level(left, total["lifetime_given"], warning, critical)
        new_notification = await notify_once(user.company_id, person["id"], level, total["cycle"])
        result.append({"employee_id": person["id"], "employee_name": person["name"],
                       "credits_assigned": total["given"], "credits_used": total["used"],
                       "credits_left": left, "level": level,
                       "new_notification": new_notification})
    return sorted(result, key=lambda row: (row["credits_left"], row["employee_name"]))


@router.get("/company/timeseries")
async def company_timeseries(user: Manager, response: Response, date_from: date | None = None,
                             date_to: date | None = None) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    start, end = _range(date_from, date_to)
    _, _, entries = credit_snapshot()
    charges = {entry["id"]: entry for entry in entries
               if entry["company_id"] == user.company_id and entry["type"] == "charged"}
    refunded = {entry.get("charge_id") for entry in entries
                if entry["company_id"] == user.company_id and entry["type"] == "refunded"}
    days: dict[str, int] = defaultdict(int)
    for entry in charges.values():
        day = entry["time"][:10]
        if entry["id"] not in refunded and start.isoformat() <= day <= end.isoformat():
            days[day] += entry["amount"]
    return [{"date": day, "credits_used": used} for day, used in sorted(days.items())]
