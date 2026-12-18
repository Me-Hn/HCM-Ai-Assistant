"""Identity and company administration routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.auth import Action, Identity, get_current_user, require
from app.config import get_settings
from app.connectors import get_credit_connector
from app.connectors.mock import ConnectorDataError


router = APIRouter()
CompanyName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=200,
        strict=True,
    ),
]


class RegisterCompanyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: CompanyName


class RegisterEmployeeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: CompanyName


@router.get("/dev/companies")
async def development_companies_route(
    user: Annotated[Identity, Depends(require(Action.ASSIGN_CREDITS))],
) -> list[dict[str, str]]:
    """Offer registered companies to mock credit managers during development."""

    del user
    if get_settings().data_mode != "mock":
        raise HTTPException(status_code=404)
    return [
        {"id": company["id"], "name": company["name"]}
        for company in get_credit_connector().list_companies()
    ]


@router.get("/dev/employees")
async def development_employees_route(
    user: Annotated[Identity, Depends(require(Action.ASSIGN_CREDITS))],
) -> list[dict]:
    """Offer mock employees to the development login form."""

    del user
    if get_settings().data_mode != "mock":
        raise HTTPException(status_code=404)
    connector = get_credit_connector()
    return [
        {"id": employee["id"], "name": employee["name"], "company_id": company["id"],
         "active": employee.get("active", True), "credit_balance": employee["credit_balance"]}
        for company in connector.list_companies()
        for employee in connector.list_company_employees(company["id"])
        if employee["role"] == "employee"
    ]


@router.get("/me")
async def current_user_route(
    user: Annotated[Identity, Depends(get_current_user)],
) -> dict[str, str]:
    """Return only the identity verified by the backend."""

    return {
        "user_id": user.user_id,
        "company_id": user.company_id,
        "role": user.role.value,
    }


@router.post("/admin/companies")
async def register_company_route(
    body: RegisterCompanyRequest,
    user: Annotated[Identity, Depends(require(Action.REGISTER_COMPANY))],
) -> dict:
    """Register a company through the configured connector."""

    del user
    return get_credit_connector().register_company(body.name)


@router.get("/company/employees")
async def company_employees_route(
    user: Annotated[
        Identity,
        Depends(require(Action.VIEW_COMPANY_EMPLOYEES)),
    ],
) -> list[dict]:
    """List people from the verified user's own company."""

    return get_credit_connector().list_company_employees(user.company_id)


@router.post("/company/employees")
async def register_employee_route(
    body: RegisterEmployeeRequest,
    user: Annotated[Identity, Depends(require(Action.REGISTER_EMPLOYEE))],
) -> dict:
    """Add an employee with no credits to the manager's verified company."""

    connector = get_credit_connector()
    if connector.get_company(user.company_id) is None:
        raise HTTPException(status_code=404, detail="Company was not found")
    try:
        return connector.register_employee(user.company_id, body.name)
    except ConnectorDataError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/company/employees/{employee_id}/deactivate")
async def deactivate_employee_route(
    employee_id: str,
    user: Annotated[Identity, Depends(require(Action.DEACTIVATE_EMPLOYEE))],
) -> dict:
    """Deactivate an employee in the manager's own company without erasing history."""
    try:
        employee = get_credit_connector().deactivate_employee(user.company_id, employee_id)
    except ConnectorDataError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found in your company")
    return employee


@router.post("/company/employees/{employee_id}/activate")
async def activate_employee_route(
    employee_id: str,
    user: Annotated[Identity, Depends(require(Action.ACTIVATE_EMPLOYEE))],
) -> dict:
    """Restore an employee's AI access in the manager's own active company."""
    try:
        employee = get_credit_connector().activate_employee(user.company_id, employee_id)
    except ConnectorDataError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found in your company")
    return employee


@router.post("/admin/companies/{company_id}/deactivate")
async def deactivate_company_route(
    company_id: str,
    user: Annotated[Identity, Depends(require(Action.DEACTIVATE_COMPANY))],
) -> dict:
    """Disable company AI access and return unused credits while retaining history."""
    try:
        company = get_credit_connector().deactivate_company(company_id, user.user_id)
    except ConnectorDataError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return company


@router.post("/admin/companies/{company_id}/activate")
async def activate_company_route(
    company_id: str,
    user: Annotated[Identity, Depends(require(Action.ACTIVATE_COMPANY))],
) -> dict:
    """Restore company AI access with zero credits and preserve its history."""
    try:
        company = get_credit_connector().activate_company(company_id, user.user_id)
    except ConnectorDataError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return company
