"""Server-owned role permissions for the HCM AI assistant."""

from enum import StrEnum

from app.auth.roles import Role
from app.auth.service import Identity


class Action(StrEnum):
    ASK_POLICY_QUESTION = "ask_policy_question"
    VIEW_OWN_DATA = "view_own_data"
    ASSIGN_CREDITS = "assign_credits"
    RETURN_EMPLOYEE_CREDITS = "return_employee_credits"
    REGISTER_EMPLOYEE = "register_employee"
    DEACTIVATE_EMPLOYEE = "deactivate_employee"
    ACTIVATE_EMPLOYEE = "activate_employee"
    DEACTIVATE_COMPANY = "deactivate_company"
    ACTIVATE_COMPANY = "activate_company"
    REGISTER_COMPANY = "register_company"
    GIVE_COMPANY_CREDITS = "give_company_credits"
    RETURN_COMPANY_CREDITS = "return_company_credits"
    VIEW_CREDIT_POOL = "view_credit_pool"
    VIEW_CREDIT_LEDGER = "view_credit_ledger"
    VIEW_COMPANIES = "view_companies"
    VIEW_CREDIT_PRICES = "view_credit_prices"
    MANAGE_POLICIES = "manage_policies"
    SEARCH_POLICIES = "search_policies"
    READ_POLICY_DOCUMENT = "read_policy_document"
    BROWSE_POLICY_LIBRARY = "browse_policy_library"
    VIEW_COMPANY_EMPLOYEES = "view_company_employees"
    EXPORT_DATA = "export_data"
    VIEW_PROVIDER_USAGE = "view_provider_usage"
    VIEW_COMPANY_USAGE = "view_company_usage"
    MANAGE_MODEL_SETTINGS = "manage_model_settings"


ROLE_PERMISSIONS: dict[Role, frozenset[Action]] = {
    Role.EMPLOYEE: frozenset(
        {
            Action.ASK_POLICY_QUESTION,
            Action.VIEW_OWN_DATA,
            Action.VIEW_CREDIT_PRICES,
            Action.SEARCH_POLICIES,
            Action.READ_POLICY_DOCUMENT,
            Action.EXPORT_DATA,
        }
    ),
    Role.MANAGER: frozenset({Action.ASK_POLICY_QUESTION, Action.EXPORT_DATA}),
    Role.HR: frozenset({Action.ASK_POLICY_QUESTION, Action.EXPORT_DATA}),
    Role.CREDIT_MANAGER: frozenset(
        {
            Action.ASK_POLICY_QUESTION,
            Action.VIEW_OWN_DATA,
            Action.ASSIGN_CREDITS,
            Action.RETURN_EMPLOYEE_CREDITS,
            Action.REGISTER_EMPLOYEE,
            Action.DEACTIVATE_EMPLOYEE,
            Action.ACTIVATE_EMPLOYEE,
            Action.VIEW_CREDIT_POOL,
            Action.VIEW_CREDIT_PRICES,
            Action.MANAGE_POLICIES,
            Action.SEARCH_POLICIES,
            Action.READ_POLICY_DOCUMENT,
            Action.BROWSE_POLICY_LIBRARY,
            Action.VIEW_COMPANY_EMPLOYEES,
            Action.VIEW_COMPANY_USAGE,
            Action.EXPORT_DATA,
        }
    ),
    Role.PRODUCT_OWNER: frozenset(
        {
            Action.ASK_POLICY_QUESTION,
            Action.VIEW_OWN_DATA,
            Action.REGISTER_COMPANY,
            Action.DEACTIVATE_COMPANY,
            Action.ACTIVATE_COMPANY,
            Action.GIVE_COMPANY_CREDITS,
            Action.RETURN_COMPANY_CREDITS,
            Action.VIEW_CREDIT_POOL,
            Action.VIEW_CREDIT_LEDGER,
            Action.VIEW_COMPANIES,
            Action.VIEW_CREDIT_PRICES,
            Action.MANAGE_POLICIES,
            Action.SEARCH_POLICIES,
            Action.READ_POLICY_DOCUMENT,
            Action.BROWSE_POLICY_LIBRARY,
            Action.VIEW_COMPANY_EMPLOYEES,
            Action.EXPORT_DATA,
            Action.VIEW_PROVIDER_USAGE,
            Action.MANAGE_MODEL_SETTINGS,
        }
    ),
}


def can(user: Identity, action: Action | str) -> bool:
    """Return whether a verified identity may perform an action."""

    try:
        role = Role(user.role)
        known_action = Action(action)
    except ValueError:
        return False
    return known_action in ROLE_PERMISSIONS.get(role, frozenset())


def same_company(user: Identity, company_id: str) -> bool:
    """Allow access to the user's company, or all companies for product owner."""

    try:
        role = Role(user.role)
    except ValueError:
        return False
    return role is Role.PRODUCT_OWNER or user.company_id == company_id
