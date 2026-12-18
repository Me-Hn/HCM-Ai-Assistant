"""Data operations required by the credit rules."""

from contextlib import AbstractContextManager
from typing import NotRequired, Protocol, TypedDict


class CompanyRecord(TypedDict):
    id: str
    name: str
    credit_pool: int
    active: NotRequired[bool]
    deactivated_at: NotRequired[str]
    returned_credits: NotRequired[int]


class EmployeeCreditRecord(TypedDict):
    user_id: str
    name: str
    company_id: str
    role: str
    balance: int
    active: NotRequired[bool]


class CompanyEmployeeRecord(TypedDict):
    id: str
    name: str
    role: str
    credit_balance: int
    active: NotRequired[bool]
    deactivated_at: NotRequired[str]
    reclaimed_credits: NotRequired[int]


class LedgerEntry(TypedDict):
    id: str
    time: str
    type: str
    company_id: str
    user_id: str
    amount: int
    balance_after: int
    request_id: str
    charge_id: NotRequired[str]
    intent: NotRequired[str]
    module: NotRequired[str]
    complexity: NotRequired[str]
    funding_source: NotRequired[str]


class CreditConnector(Protocol):
    """Storage boundary used by credit business rules."""

    def transaction(self) -> AbstractContextManager[None]: ...

    def get_company(self, company_id: str) -> CompanyRecord | None: ...

    def list_companies(self) -> list[CompanyRecord]: ...

    def deactivate_company(self, company_id: str, actor_id: str) -> CompanyRecord | None: ...

    def activate_company(self, company_id: str, actor_id: str) -> CompanyRecord | None: ...

    def register_company(self, name: str) -> CompanyRecord: ...

    def register_employee(self, company_id: str, name: str) -> CompanyEmployeeRecord: ...

    def deactivate_employee(self, company_id: str, user_id: str) -> CompanyEmployeeRecord | None: ...

    def activate_employee(self, company_id: str, user_id: str) -> CompanyEmployeeRecord | None: ...

    def list_company_employees(
        self,
        company_id: str,
    ) -> list[CompanyEmployeeRecord]: ...

    def get_employee_balance(
        self,
        user_id: str,
    ) -> EmployeeCreditRecord | None: ...

    def save_company_pool(self, company_id: str, balance: int) -> None: ...

    def save_employee_balance(self, user_id: str, balance: int) -> None: ...

    def append_ledger_entry(self, entry: LedgerEntry) -> None: ...

    def get_ledger_entries(self) -> list[LedgerEntry]: ...

    def get_price_list(self) -> dict[str, int]: ...
