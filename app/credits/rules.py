"""Business rules for company and employee credits."""

import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.audit import log_event
from app.auth import Action, Identity, Role, can, same_company
from app.connectors import get_credit_connector
from app.connectors.base import (
    CompanyRecord,
    CreditConnector,
    EmployeeCreditRecord,
    LedgerEntry,
)
from app.credits.pricing import INTENT_COMPLEXITY, INTENT_MODULE


class CreditError(RuntimeError):
    """Base error for rejected credit operations."""


class PermissionDenied(CreditError):
    pass


class InvalidAmount(CreditError):
    pass


class CreditNotFound(CreditError):
    pass


class InsufficientCredits(CreditError):
    pass


class AlreadyRefunded(CreditError):
    pass


class PriceNotFound(CreditError):
    pass


async def give_company_credits(
    product_owner: Identity,
    company_id: str,
    amount: int,
    *,
    request_id: UUID | None = None,
) -> LedgerEntry:
    """Add credits to a company pool as the product owner."""

    _validate_amount(amount)
    if not can(product_owner, Action.GIVE_COMPANY_CREDITS):
        raise PermissionDenied("Only the product owner can give company credits")

    connector = get_credit_connector()
    with connector.transaction():
        company = connector.get_company(company_id)
        if company is None or not company.get("active", True):
            raise CreditNotFound(f"Company '{company_id}' was not found")
        if company["credit_pool"] < 0:
            raise CreditError("Company credit pool is invalid")
        prior = _prior_movement(
            connector, request_id, "given", company_id, product_owner.user_id, amount
        )
        if prior is not None:
            return prior

        balance_after = company["credit_pool"] + amount
        entry = _ledger_entry(
            movement_type="given",
            company_id=company_id,
            user_id=product_owner.user_id,
            amount=amount,
            balance_after=balance_after,
            request_id=request_id,
        )
        connector.save_company_pool(company_id, balance_after)
        try:
            connector.append_ledger_entry(entry)
        except Exception:
            connector.save_company_pool(company_id, company["credit_pool"])
            raise

    await _audit_move(product_owner, "give_company_credits", entry)
    return entry


async def assign_credits(
    credit_manager: Identity,
    employee_id: str,
    amount: int,
    *,
    request_id: UUID | None = None,
) -> LedgerEntry:
    """Move company-pool credits to an employee in the same company."""

    _validate_amount(amount)
    if not can(credit_manager, Action.ASSIGN_CREDITS):
        raise PermissionDenied("Only a credit manager can assign credits")

    connector = get_credit_connector()
    with connector.transaction():
        employee = connector.get_employee_balance(employee_id)
        if employee is None or employee["role"] != Role.EMPLOYEE.value or not employee.get("active", True):
            raise CreditNotFound(f"Employee '{employee_id}' was not found")
        if not same_company(credit_manager, employee["company_id"]):
            raise PermissionDenied("Credit managers can assign only in their company")

        company = connector.get_company(credit_manager.company_id)
        if company is None or not company.get("active", True):
            raise CreditNotFound(
                f"Company '{credit_manager.company_id}' was not found"
            )
        if company["id"] != employee["company_id"]:
            raise PermissionDenied("Employee does not belong to the manager's company")
        if company["credit_pool"] < 0 or employee["balance"] < 0:
            raise CreditError("Stored credit balance is invalid")
        prior = _prior_movement(
            connector, request_id, "assigned", company["id"], employee_id, amount
        )
        if prior is not None:
            return prior
        if company["credit_pool"] < amount:
            raise InsufficientCredits("Company pool does not have enough credits")

        pool_after = company["credit_pool"] - amount
        employee_balance_after = employee["balance"] + amount
        entry = _ledger_entry(
            movement_type="assigned",
            company_id=company["id"],
            user_id=employee_id,
            amount=amount,
            balance_after=employee_balance_after,
            request_id=request_id,
        )
        connector.save_company_pool(company["id"], pool_after)
        try:
            connector.save_employee_balance(employee_id, employee_balance_after)
            connector.append_ledger_entry(entry)
        except Exception:
            connector.save_employee_balance(employee_id, employee["balance"])
            connector.save_company_pool(company["id"], company["credit_pool"])
            raise

    await _audit_move(credit_manager, "assign_credits", entry)
    return entry


async def return_employee_credits(
    manager: Identity, employee_id: str, amount: int, *, request_id: UUID | None = None,
) -> LedgerEntry:
    """Return unused employee credits to the manager's company pool."""
    _validate_amount(amount)
    if not can(manager, Action.RETURN_EMPLOYEE_CREDITS):
        raise PermissionDenied("Only a company admin can return employee credits")
    connector = get_credit_connector()
    with connector.transaction():
        employee = connector.get_employee_balance(employee_id)
        if employee is None or employee["role"] != Role.EMPLOYEE.value:
            raise CreditNotFound(f"Employee '{employee_id}' was not found")
        if employee["company_id"] != manager.company_id:
            raise PermissionDenied("Employee does not belong to your company")
        company = connector.get_company(manager.company_id)
        if company is None:
            raise CreditNotFound(f"Company '{manager.company_id}' was not found")
        prior = _prior_movement(connector, request_id, "returned_to_company", manager.company_id, employee_id, amount)
        if prior is not None:
            return prior
        if employee["balance"] < amount:
            raise InsufficientCredits("Employee does not have that many unused credits")
        if employee["balance"] < 0 or company["credit_pool"] < 0:
            raise CreditError("Stored credit balance is invalid")
        entry = _ledger_entry(movement_type="returned_to_company", company_id=manager.company_id,
                              user_id=employee_id, amount=amount, balance_after=employee["balance"] - amount,
                              request_id=request_id)
        connector.save_employee_balance(employee_id, employee["balance"] - amount)
        try:
            connector.save_company_pool(manager.company_id, company["credit_pool"] + amount)
            connector.append_ledger_entry(entry)
        except Exception:
            connector.save_employee_balance(employee_id, employee["balance"])
            connector.save_company_pool(manager.company_id, company["credit_pool"])
            raise
    await _audit_move(manager, "return_employee_credits", entry)
    return entry


async def return_company_credits(
    owner: Identity, company_id: str, amount: int, *, request_id: UUID | None = None,
) -> LedgerEntry:
    """Remove unused credits from a company pool and record the return."""
    _validate_amount(amount)
    if not can(owner, Action.RETURN_COMPANY_CREDITS):
        raise PermissionDenied("Only the product owner can return company credits")
    connector = get_credit_connector()
    with connector.transaction():
        company = connector.get_company(company_id)
        if company is None:
            raise CreditNotFound(f"Company '{company_id}' was not found")
        prior = _prior_movement(connector, request_id, "returned_to_owner", company_id, owner.user_id, amount)
        if prior is not None:
            return prior
        if company["credit_pool"] < amount:
            raise InsufficientCredits("Company pool does not have that many unused credits")
        if company["credit_pool"] < 0:
            raise CreditError("Company credit pool is invalid")
        entry = _ledger_entry(movement_type="returned_to_owner", company_id=company_id,
                              user_id=owner.user_id, amount=amount,
                              balance_after=company["credit_pool"] - amount, request_id=request_id)
        connector.save_company_pool(company_id, company["credit_pool"] - amount)
        try:
            connector.append_ledger_entry(entry)
        except Exception:
            connector.save_company_pool(company_id, company["credit_pool"])
            raise
    await _audit_move(owner, "return_company_credits", entry)
    return entry


def check_balance(user: Identity, price_level: str) -> bool:
    """Return whether the verified user can afford a configured price."""

    connector = get_credit_connector()
    price = _price(connector, price_level)
    balance, _ = _billable_balance(connector, user)
    return balance >= price


def check_amount(user: Identity, amount: int) -> bool:
    """Check a server-configured price against the verified user's credit source."""

    if type(amount) is not int or amount <= 0:
        raise CreditError("Charge amount is invalid")
    balance, _ = _billable_balance(get_credit_connector(), user)
    return balance >= amount


async def charge(
    user: Identity,
    action: str,
    price_level: str,
    *,
    request_id: UUID | None = None,
    amount_override: int | None = None,
) -> LedgerEntry:
    """Atomically debit a fixed price; callers refund it if execution fails."""

    if not action.strip():
        raise CreditError("Action is required")
    configured_level = INTENT_COMPLEXITY.get(action)
    if configured_level is None:
        raise CreditError("Operation has no configured credit price")
    export_override = action == "create_export_job" and amount_override is not None
    if price_level != configured_level and not (export_override and price_level == "Standard"):
        raise CreditError("Operation price level does not match configured pricing")
    if amount_override is not None and (not export_override or type(amount_override) is not int or amount_override <= 0):
        raise CreditError("Operation price override is invalid")

    connector = get_credit_connector()
    with connector.transaction():
        price = amount_override if export_override else _price(connector, price_level)
        balance, funding_source = _billable_balance(connector, user)
        if request_id is not None:
            prior = next(
                (entry for entry in connector.get_ledger_entries()
                 if entry["request_id"] == str(request_id) and entry["type"] == "charged"),
                None,
            )
            if prior is not None:
                if (prior["user_id"] != user.user_id
                    or prior["company_id"] != user.company_id
                    or prior["amount"] != price
                    or prior.get("intent") != action
                    or prior.get("funding_source", "user_account") != funding_source):
                    raise CreditError("Request ID has already been used for a different charge")
                if any(
                    entry["type"] == "refunded" and entry.get("charge_id") == prior["id"]
                    for entry in connector.get_ledger_entries()
                ):
                    raise CreditError("Request ID has already been refunded")
                return prior
        if balance < price:
            raise InsufficientCredits("The credit source does not have enough credits")

        balance_after = balance - price
        _save_billable_balance(connector, user, funding_source, balance_after)
        entry = _ledger_entry(
            movement_type="charged",
            company_id=user.company_id,
            user_id=user.user_id,
            amount=price,
            balance_after=balance_after,
            request_id=request_id,
        )
        entry["intent"] = action
        entry["complexity"] = price_level
        entry["funding_source"] = funding_source
        if action in INTENT_MODULE:
            entry["module"] = INTENT_MODULE[action]
        try:
            connector.append_ledger_entry(entry)
        except Exception:
            _save_billable_balance(connector, user, funding_source, balance)
            raise

    try:
        await _audit_move(user, "charge", entry, {"credit_action": action})
    except (Exception, asyncio.CancelledError):
        # The debit is already durable in mock storage. Release it if the
        # required audit write prevented execution from starting.
        await refund(user, entry["id"], request_id=request_id)
        raise
    return entry


async def refund(
    user: Identity,
    charge_id: str,
    *,
    request_id: UUID | None = None,
) -> LedgerEntry:
    """Refund one charge to the same verified user, at most once."""

    connector = get_credit_connector()
    with connector.transaction():
        entries = connector.get_ledger_entries()
        original = next(
            (
                entry
                for entry in entries
                if entry["id"] == charge_id and entry["type"] == "charged"
            ),
            None,
        )
        if original is None:
            raise CreditNotFound(f"Charge '{charge_id}' was not found")
        if (
            original["user_id"] != user.user_id
            or original["company_id"] != user.company_id
        ):
            raise PermissionDenied("A charge can be refunded only to its owner")
        if any(
            entry["type"] == "refunded" and entry.get("charge_id") == charge_id
            for entry in entries
        ):
            raise AlreadyRefunded("Charge has already been refunded")

        funding_source = original.get("funding_source", "user_account")
        if funding_source == "company_pool":
            if user.role is not Role.CREDIT_MANAGER:
                raise PermissionDenied("Only a credit manager can refund a company pool charge")
            company = connector.get_company(user.company_id)
            if company is None:
                raise CreditNotFound(f"Company '{user.company_id}' was not found")
            balance = company["credit_pool"]
        elif funding_source == "user_account":
            balance = _own_balance(connector, user)["balance"]
        else:
            raise CreditError("Charge has an unknown credit source")
        balance_after = balance + original["amount"]
        _save_billable_balance(connector, user, funding_source, balance_after)
        entry = _ledger_entry(
            movement_type="refunded",
            company_id=user.company_id,
            user_id=user.user_id,
            amount=original["amount"],
            balance_after=balance_after,
            request_id=request_id,
            charge_id=charge_id,
        )
        entry["funding_source"] = funding_source
        try:
            connector.append_ledger_entry(entry)
        except Exception:
            _save_billable_balance(connector, user, funding_source, balance)
            raise

    await _audit_move(user, "refund", entry)
    return entry


def get_own_balance(user: Identity) -> dict[str, int]:
    """Return only the verified user's credit balance."""

    if not can(user, Action.VIEW_OWN_DATA):
        raise PermissionDenied("You cannot view this credit balance")
    employee = _own_balance(get_credit_connector(), user)
    if employee["role"] != user.role.value or employee["balance"] < 0:
        raise PermissionDenied("The credit account is unavailable")
    return {"balance": employee["balance"]}


def get_company_pools(user: Identity) -> list[CompanyRecord]:
    """Return the caller's pool, or all pools for the product owner."""

    if not can(user, Action.VIEW_CREDIT_POOL):
        raise PermissionDenied("You cannot view company credit pools")

    connector = get_credit_connector()
    if user.role is Role.PRODUCT_OWNER:
        return connector.list_companies()

    company = connector.get_company(user.company_id)
    if company is None:
        raise CreditNotFound(f"Company '{user.company_id}' was not found")
    return [company]


def get_credit_ledger(user: Identity) -> list[LedgerEntry]:
    """Return credit history only to the authorized platform owner."""

    if not can(user, Action.VIEW_CREDIT_LEDGER):
        raise PermissionDenied("You cannot view credit ledger entries")

    entries = get_credit_connector().get_ledger_entries()
    return entries


def get_companies(user: Identity) -> list[CompanyRecord]:
    """Return all companies to the product owner."""

    if not can(user, Action.VIEW_COMPANIES):
        raise PermissionDenied("You cannot view companies")
    return get_credit_connector().list_companies()


def get_prices(user: Identity) -> dict[str, int]:
    """Return the configured price list to a verified user."""

    if not can(user, Action.VIEW_CREDIT_PRICES):
        raise PermissionDenied("You cannot view credit prices")
    return get_credit_connector().get_price_list()


def _validate_amount(amount: int) -> None:
    if type(amount) is not int or amount <= 0:
        raise InvalidAmount("Credit amount must be a whole number above zero")


def _prior_movement(
    connector: CreditConnector,
    request_id: UUID | None,
    movement_type: str,
    company_id: str,
    user_id: str,
    amount: int,
) -> LedgerEntry | None:
    if request_id is None:
        return None
    prior = next(
        (entry for entry in connector.get_ledger_entries()
         if entry["request_id"] == str(request_id)),
        None,
    )
    if prior is None:
        return None
    if (prior["type"] != movement_type
        or prior["company_id"] != company_id
        or prior["user_id"] != user_id
        or prior["amount"] != amount):
        raise CreditError("Request ID has already been used for a different movement")
    return prior


def _price(connector: CreditConnector, price_level: str) -> int:
    price = connector.get_price_list().get(price_level)
    if price is None:
        raise PriceNotFound(f"Price level '{price_level}' was not found")
    if type(price) is not int or price <= 0:
        raise CreditError(f"Price level '{price_level}' is invalid")
    return price


def _own_balance(
    connector: CreditConnector,
    user: Identity,
) -> EmployeeCreditRecord:
    employee = connector.get_employee_balance(user.user_id)
    if employee is None or employee["company_id"] != user.company_id:
        raise CreditNotFound("Credit balance was not found for this user")
    return employee


def _spendable_balance(
    connector: CreditConnector,
    user: Identity,
) -> EmployeeCreditRecord:
    try:
        role = Role(user.role)
    except ValueError as error:
        raise PermissionDenied("Unknown credit account role") from error
    employee = _own_balance(connector, user)
    if not employee.get("active", True):
        raise PermissionDenied("This employee account is deactivated")
    if employee["role"] != role.value:
        raise PermissionDenied("The credit account role does not match the verified user")
    if employee["balance"] < 0:
        raise CreditError("Stored credit balance is invalid")
    company = connector.get_company(user.company_id) if role is not Role.PRODUCT_OWNER else None
    if role is not Role.PRODUCT_OWNER and (company is None or not company.get("active", True)):
        raise CreditNotFound("Company was not found for this credit account")
    return employee


def _billable_balance(connector: CreditConnector, user: Identity) -> tuple[int, str]:
    """Use the company pool for credit managers and personal credits for others."""

    if user.role is Role.CREDIT_MANAGER:
        account = connector.get_employee_balance(user.user_id)
        if account is not None and (
            account["company_id"] != user.company_id
            or account["role"] != Role.CREDIT_MANAGER.value
        ):
            raise PermissionDenied("The credit account does not match the verified manager")
        company = connector.get_company(user.company_id)
        if company is None or not company.get("active", True):
            raise CreditNotFound(f"Company '{user.company_id}' was not found")
        if company["credit_pool"] < 0:
            raise CreditError("Company credit pool is invalid")
        return company["credit_pool"], "company_pool"
    return _spendable_balance(connector, user)["balance"], "user_account"


def _save_billable_balance(
    connector: CreditConnector, user: Identity, funding_source: str, balance: int,
) -> None:
    if funding_source == "company_pool":
        connector.save_company_pool(user.company_id, balance)
    else:
        connector.save_employee_balance(user.user_id, balance)


def _ledger_entry(
    *,
    movement_type: str,
    company_id: str,
    user_id: str,
    amount: int,
    balance_after: int,
    request_id: UUID | None,
    charge_id: str | None = None,
) -> LedgerEntry:
    entry: LedgerEntry = {
        "id": str(uuid4()),
        "time": datetime.now(timezone.utc).isoformat(),
        "type": movement_type,
        "company_id": company_id,
        "user_id": user_id,
        "amount": amount,
        "balance_after": balance_after,
        "request_id": str(request_id or uuid4()),
    }
    if charge_id is not None:
        entry["charge_id"] = charge_id
    return entry


async def _audit_move(
    actor: Identity,
    action: str,
    entry: LedgerEntry,
    extra_details: dict[str, str] | None = None,
) -> None:
    details: dict[str, str | int] = {
        "ledger_id": entry["id"],
        "movement_type": entry["type"],
        "amount": entry["amount"],
        "balance_after": entry["balance_after"],
    }
    details.update(extra_details or {})
    await log_event(
        request_id=UUID(entry["request_id"]),
        user_id=actor.user_id,
        company_id=actor.company_id,
        role=actor.role.value,
        event_type="credit_move",
        action=action,
        result="success",
        details=details,
    )
