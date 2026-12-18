"""Allowed datasets, filters, and scopes for exports."""

from typing import Any

from app.auth import Identity, Role


COLUMNS = {
    "company_credits": ("company_id", "company_name", "credits"),
    "employee_credits": ("employee_id", "employee_name", "credits"),
    "company_employees": ("employee_id", "employee_name", "company_name"),
    "company_directory": ("company_id", "company_name"),
    "employee_access": ("employee_id", "employee_name", "company_name", "access_status", "credits"),
    "company_access": ("company_id", "company_name", "access_status", "credits"),
    "leave_balances": ("employee_id", "employee_name", "leave_type", "balance"),
    "follow_up_leads": ("employee_id", "employee_name", "status"),
}
FILTERS = {
    "company_credits": {"credits_lt": int, "name_contains": str},
    "employee_credits": {"credits_lt": int, "name_contains": str},
    "company_employees": {"company_name": str},
    "company_directory": {},
    "employee_access": {"company_name": str, "access_status": str, "name_contains": str, "credits_lt": int},
    "company_access": {"company_name": str, "access_status": str, "credits_lt": int},
    "leave_balances": {"balance_lt": int, "leave_type": str},
    "follow_up_leads": {"status": str, "name_contains": str},
}


class ExportDenied(PermissionError):
    pass


class ExportInputError(ValueError):
    pass


def validate_query(user: Identity, dataset: str, filters: dict[str, Any]) -> dict[str, Any]:
    """Validate the query and derive its scope from verified identity."""

    if dataset not in COLUMNS:
        raise ExportInputError("Dataset is not supported")
    if not isinstance(filters, dict):
        raise ExportInputError("Filters must be an object")
    clean: dict[str, Any] = {}
    for key, value in filters.items():
        expected = FILTERS[dataset].get(key)
        if expected is None or type(value) is not expected:
            raise ExportInputError("Filter is not supported")
        if expected is str and (not value.strip() or len(value) > 100):
            raise ExportInputError("Filter text is invalid")
        clean[key] = value.strip() if expected is str else value
    if dataset in {"employee_access", "company_access"} and clean.get("access_status", "inactive") not in {"active", "inactive"}:
        raise ExportInputError("Access status must be active or inactive")

    role = user.role
    if dataset == "company_credits" and role is Role.PRODUCT_OWNER:
        return clean
    if dataset == "company_directory" and role is Role.PRODUCT_OWNER:
        return clean
    if dataset == "company_access" and role in {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER}:
        return clean
    if dataset == "employee_access" and role in {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER}:
        return clean
    if dataset == "employee_credits" and role is Role.CREDIT_MANAGER:
        return clean
    if dataset == "company_employees" and role is Role.CREDIT_MANAGER:
        return clean
    if dataset == "company_employees" and role is Role.PRODUCT_OWNER:
        if "company_name" not in clean:
            raise ExportInputError("Choose a company for an employee list")
        return clean
    if dataset == "leave_balances":
        if role is Role.EMPLOYEE:
            return clean
        if role is Role.MANAGER and user.team_id:
            return clean
        if role is Role.HR:
            return clean
    if dataset == "follow_up_leads" and role in {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER}:
        return clean
    raise ExportDenied("You don't have access to this data")
