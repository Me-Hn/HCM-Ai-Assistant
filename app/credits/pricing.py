"""Server-owned mapping from supported operations to fixed price levels."""

from app.connectors.base import CreditConnector


# Most prices live in mock_data/price_list.json. Export prices use export_settings.
INTENT_COMPLEXITY = {
    "get_leave_balance": "Simple",
    "get_employee_profile": "Simple",
    "search_policies": "Standard",
    "get_policy_document": "Standard",
    "list_follow_up_leads": "Standard",
    "create_export_job": "Complex",
    "start_policy_owner_workflow": "Complex",
    "request_approval": "Standard",
    "send_notification": "Simple",
}

INTENT_MODULE = {
    "get_leave_balance": "leave",
    "get_employee_profile": "employee_information",
    "search_policies": "hr_policies",
    "get_policy_document": "hr_policies",
    "list_follow_up_leads": "employee_information",
    "create_export_job": "employee_information",
    "start_policy_owner_workflow": "hr_policies",
    "request_approval": "employee_information",
    "send_notification": "employee_information",
}


class UnknownIntent(ValueError):
    """An operation has no configured fixed price."""


def complexity_for_intent(intent: str) -> str:
    try:
        return INTENT_COMPLEXITY[intent]
    except KeyError as error:
        raise UnknownIntent(f"No complexity is configured for '{intent}'") from error


def price_for_intent(connector: CreditConnector, intent: str) -> int:
    """Resolve a validated operation against the existing price list."""

    if intent == "create_export_job":
        raise UnknownIntent("Export prices come from export_settings")
    level = complexity_for_intent(intent)
    price = connector.get_price_list().get(level)
    if type(price) is not int or price <= 0:
        raise ValueError(f"Price level '{level}' is missing or invalid")
    return price
