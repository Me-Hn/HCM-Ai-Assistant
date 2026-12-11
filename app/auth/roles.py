"""Roles returned by the verified HCM identity endpoint."""

from enum import StrEnum


class Role(StrEnum):
    EMPLOYEE = "employee"
    MANAGER = "manager"
    HR = "hr"
    CREDIT_MANAGER = "credit_manager"
    PRODUCT_OWNER = "product_owner"
