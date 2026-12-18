"""Small mock of HCM identity and export data endpoints."""

import asyncio
import json
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.auth.service import Identity
from app.connectors.mock import MockCreditConnector
from app.exports.catalog import COLUMNS, ExportDenied, ExportInputError, validate_query


app = FastAPI(title="Mock HCM Backend")

IDENTITIES = {
    "employee": {
        "user_id": "employee-a1",
        "company_id": "company-a",
        "role": "employee",
    },
    "credit-manager": {
        "user_id": "manager-a",
        "company_id": "company-a",
        "role": "credit_manager",
    },
    "product-owner": {
        "user_id": "product-owner",
        "company_id": "platform",
        "role": "product_owner",
    },
    "manager": {
        "user_id": "manager-leave-a",
        "company_id": "company-a",
        "team_id": "team-a",
        "role": "manager",
    },
    "hr": {
        "user_id": "hr-a",
        "company_id": "company-a",
        "role": "hr",
    },
}


class ExportQuery(BaseModel):
    filters: dict[str, str | int] = Field(default_factory=dict)


@app.get("/me")
async def me(authorization: Annotated[str | None, Header()] = None) -> dict[str, str]:
    """Return the identity associated with a fake bearer token."""

    token = _read_bearer_token(authorization)
    if token == "expired":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired",
        )

    identity = IDENTITIES.get(token)
    if identity is None and token.startswith("credit-manager:"):
        company_id = token.removeprefix("credit-manager:")
        connector = MockCreditConnector()
        company = connector.get_company(company_id) if company_id else None
        if company is not None:
            managers = connector.list_company_employees(company_id)
            manager = next((person for person in managers if person["role"] == "credit_manager"), None)
            identity = {
                "user_id": manager["id"] if manager else f"dev-manager-{company_id}",
                "company_id": company_id,
                "role": "credit_manager",
            }
    if identity is None and token.startswith("employee:"):
        user_id = token.removeprefix("employee:")
        employee = MockCreditConnector().get_employee_balance(user_id) if user_id else None
        if employee is not None and employee["role"] == "employee":
            identity = {
                "user_id": employee["user_id"],
                "company_id": employee["company_id"],
                "role": "employee",
            }
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token is invalid",
        )
    identity = dict(identity)
    employee = MockCreditConnector().get_employee_balance(identity["user_id"])
    if (
        employee is not None
        and employee["company_id"] == identity["company_id"]
        and employee["role"] == identity["role"]
    ):
        identity["display_name"] = employee["name"]
    return identity


def _read_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization bearer token is required",
        )

    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header must use a bearer token",
        )
    return token.strip()


async def _export_rows(
    dataset: str, filters: dict, authorization: str | None, mock_case: str | None,
) -> list[dict]:
    identity = Identity.model_validate(await me(authorization))
    try:
        clean_filters = validate_query(identity, dataset, filters)
    except ExportDenied as error:
        raise HTTPException(status_code=403, detail="No permission") from error
    except ExportInputError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    if mock_case == "no_permission":
        raise HTTPException(status_code=403, detail="No permission")
    if mock_case == "slow_server":
        await asyncio.sleep(2)
    if mock_case == "zero_rows":
        return []

    connector = MockCreditConnector()
    if dataset in {"company_employees", "employee_access", "company_access"} and identity.role.value == "credit_manager":
        own_company = connector.get_company(identity.company_id)
        requested = clean_filters.get("company_name")
        if own_company is None or (requested and requested.casefold() != own_company["name"].casefold()):
            raise HTTPException(status_code=403, detail="Employee data is limited to your own company")
    if dataset == "company_credits":
        rows = [
            {"company_id": item["id"], "company_name": item["name"], "credits": item["credit_pool"]}
            for item in connector.list_companies()
        ]
    elif dataset == "company_directory":
        rows = [
            {"company_id": item["id"], "company_name": item["name"]}
            for item in connector.list_companies()
        ]
    elif dataset == "company_access":
        rows = [
            {"company_id": item["id"], "company_name": item["name"],
             "access_status": "active" if item.get("active", True) else "inactive",
             "credits": item["credit_pool"]}
            for item in connector.list_companies()
            if identity.role.value == "product_owner" or item["id"] == identity.company_id
        ]
    elif dataset == "employee_credits":
        rows = [
            {"employee_id": item["id"], "employee_name": item["name"], "credits": item["credit_balance"]}
            for item in connector.list_company_employees(identity.company_id)
            if item["role"] == "employee"
        ]
    elif dataset == "company_employees":
        rows = [
            {"employee_id": employee["id"], "employee_name": employee["name"],
             "company_name": company["name"]}
            for company in connector.list_companies()
            if identity.role.value == "product_owner" or company["id"] == identity.company_id
            for employee in connector.list_company_employees(company["id"])
            if employee["role"] == "employee"
        ]
    elif dataset == "employee_access":
        rows = [
            {"employee_id": employee["id"], "employee_name": employee["name"],
             "company_name": company["name"],
             "access_status": "active" if company.get("active", True) and employee.get("active", True) else "inactive",
             "credits": employee["credit_balance"]}
            for company in connector.list_companies()
            if identity.role.value == "product_owner" or company["id"] == identity.company_id
            for employee in connector.list_company_employees(company["id"])
            if employee["role"] == "employee"
        ]
    else:
        data_path = Path(__file__).resolve().parents[1] / "mock_data" / "export_rows.json"
        rows = json.loads(data_path.read_text(encoding="utf-8"))[dataset]
        if identity.role.value != "product_owner":
            rows = [row for row in rows if row["company_id"] == identity.company_id]
        if dataset == "leave_balances":
            if identity.role.value == "employee":
                rows = [row for row in rows if row["employee_id"] == identity.user_id]
            elif identity.role.value == "manager":
                rows = [row for row in rows if row["team_id"] == identity.team_id]

    for key, value in clean_filters.items():
        if key.endswith("_lt"):
            column = key.removesuffix("_lt")
            rows = [row for row in rows if row[column] < value]
        elif key == "name_contains":
            name_key = "company_name" if dataset in {"company_credits", "company_access"} else "employee_name"
            rows = [row for row in rows if value.casefold() in row[name_key].casefold()]
        else:
            rows = [row for row in rows if row[key].casefold() == value.casefold()]
    return [{column: row[column] for column in COLUMNS[dataset]} for row in rows]


@app.post("/exports/{dataset}/count")
async def export_count(
    dataset: str,
    body: ExportQuery,
    authorization: Annotated[str | None, Header()] = None,
    x_mock_case: Annotated[str | None, Header()] = None,
) -> dict:
    rows = await _export_rows(dataset, body.filters, authorization, x_mock_case)
    return {"count": len(rows), "columns": list(COLUMNS[dataset])}


@app.post("/exports/{dataset}/rows")
async def export_rows(
    dataset: str,
    body: ExportQuery,
    authorization: Annotated[str | None, Header()] = None,
    x_mock_case: Annotated[str | None, Header()] = None,
) -> dict:
    rows = await _export_rows(dataset, body.filters, authorization, x_mock_case)
    return {"rows": rows}
