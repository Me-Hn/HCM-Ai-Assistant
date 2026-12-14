"""Validate and execute the small, fixed tool allowlist."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ValidationError

from app.audit import log_event
from app.auth import Action, Identity, can
from app.agent.classification import classify_question
from app.config import get_settings
from app.credits import InsufficientCredits, charge, is_credit_exempt, refund
from app.credits.pricing import INTENT_MODULE, complexity_for_intent
from app.tools import get_policy_document as document_tool
from app.tools import search_policies as search_tool
from app.tools import count_export_rows as count_export_tool
from app.tools import create_export_job as create_export_tool
from app.tools import get_export_status as export_status_tool


ALLOWED_TOOL_NAMES = frozenset(
    {
        "get_leave_balance",
        "get_employee_profile",
        "search_policies",
        "get_policy_document",
        "list_follow_up_leads",
        "count_export_rows",
        "create_export_job",
        "get_export_status",
        "start_policy_owner_workflow",
        "request_approval",
        "send_notification",
    }
)
IDENTITY_INPUT_KEYS = {"user_id", "company_id", "role"}
_call_count: ContextVar[int] = ContextVar("tool_call_count", default=0)


class ToolError(RuntimeError):
    pass


class UnknownToolError(ToolError):
    pass


class ToolUnavailableError(ToolError):
    pass


class ToolPermissionError(ToolError):
    pass


class ToolInputError(ToolError):
    pass


class ToolCreditError(ToolError):
    pass


class ToolCallLimitError(ToolError):
    pass


class ToolTimeoutError(ToolError):
    pass


Validator = Callable[[dict[str, Any]], BaseModel]
Executor = Callable[[Identity, Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolSpec:
    action: Action
    validate: Validator
    execute: Executor
    billable: bool = True


IMPLEMENTED_TOOLS = {
    "count_export_rows": ToolSpec(
        action=Action.EXPORT_DATA,
        validate=count_export_tool.validate_inputs,
        execute=count_export_tool.run,
        billable=False,
    ),
    "create_export_job": ToolSpec(
        action=Action.EXPORT_DATA,
        validate=create_export_tool.validate_inputs,
        execute=create_export_tool.run,
        billable=False,
    ),
    "get_export_status": ToolSpec(
        action=Action.EXPORT_DATA,
        validate=export_status_tool.validate_inputs,
        execute=export_status_tool.run,
        billable=False,
    ),
    "search_policies": ToolSpec(
        action=Action.SEARCH_POLICIES,
        validate=search_tool.validate_inputs,
        execute=search_tool.run,
    ),
    "get_policy_document": ToolSpec(
        action=Action.READ_POLICY_DOCUMENT,
        validate=document_tool.validate_inputs,
        execute=document_tool.run,
    ),
}


async def run_tool(
    user: Identity,
    tool_name: str,
    inputs: Mapping[str, Any],
    *,
    complete: Callable[[dict[str, Any], UUID], Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Run one allowed tool with permission, credit, timeout, and audit checks."""

    request_id = uuid4()
    price_level = "not_applicable"

    if tool_name not in ALLOWED_TOOL_NAMES:
        await _audit_tool(user, request_id, str(tool_name), "denied", price_level)
        raise UnknownToolError("Tool is not allowed")

    spec = IMPLEMENTED_TOOLS.get(tool_name)
    if spec is not None and spec.billable:
        price_level = complexity_for_intent(tool_name)

    settings = get_settings()
    calls = _call_count.get() + 1
    _call_count.set(calls)
    if calls > settings.tool_call_limit_per_request:
        await _audit_tool(user, request_id, tool_name, "denied", price_level)
        raise ToolCallLimitError("Tool call limit reached for this request")

    if spec is None:
        await _audit_tool(user, request_id, tool_name, "denied", price_level)
        raise ToolUnavailableError("Tool is not implemented yet")

    if not can(user, spec.action):
        await _audit_tool(user, request_id, tool_name, "denied", price_level)
        raise ToolPermissionError("You do not have permission to use this tool")

    if not isinstance(inputs, Mapping):
        await _audit_tool(user, request_id, tool_name, "denied", price_level)
        raise ToolInputError("Tool inputs must be an object")
    safe_inputs = {
        key: value
        for key, value in inputs.items()
        if key not in IDENTITY_INPUT_KEYS
    }
    try:
        validated_inputs = spec.validate(safe_inputs)
    except ValidationError as error:
        await _audit_tool(user, request_id, tool_name, "denied", price_level)
        raise ToolInputError("Tool inputs are invalid") from error

    if tool_name == "search_policies":
        classification = classify_question(validated_inputs.question)
        if classification.intent != tool_name or classification.status not in {"supported", "catalog"}:
            await _audit_tool(user, request_id, tool_name, "denied", price_level)
            raise ToolInputError("Question is outside supported policy search")

    credit_exempt = spec.billable and is_credit_exempt(user)
    if not spec.billable or credit_exempt:
        try:
            async with asyncio.timeout(settings.tool_timeout_seconds):
                output = await spec.execute(user, validated_inputs)
            if complete is not None:
                output = await complete(output, request_id)
        except TimeoutError as error:
            await _audit_tool(user, request_id, tool_name, "error", price_level)
            raise ToolTimeoutError("Tool execution timed out") from error
        except (Exception, asyncio.CancelledError):
            await _audit_tool(user, request_id, tool_name, "error", price_level)
            raise
        if credit_exempt:
            await _audit_usage(user, request_id, tool_name, price_level, 0, "completed")
        await _audit_tool(user, request_id, tool_name, "success", price_level)
        return output

    try:
        debit = await charge(user, tool_name, price_level, request_id=request_id)
    except InsufficientCredits as error:
        await _audit_tool(user, request_id, tool_name, "denied", price_level)
        raise ToolCreditError("Not enough credits") from error
    except Exception:
        await _audit_tool(user, request_id, tool_name, "error", price_level)
        raise

    try:
        async with asyncio.timeout(settings.tool_timeout_seconds):
            output = await spec.execute(user, validated_inputs)
        if complete is not None:
            output = await complete(output, request_id)
    except TimeoutError as error:
        await refund(user, debit["id"], request_id=request_id)
        await _audit_usage(user, request_id, tool_name, price_level, debit["amount"], "refunded")
        await _audit_tool(user, request_id, tool_name, "error", price_level)
        raise ToolTimeoutError("Tool execution timed out") from error
    except (Exception, asyncio.CancelledError):
        await refund(user, debit["id"], request_id=request_id)
        await _audit_usage(user, request_id, tool_name, price_level, debit["amount"], "refunded")
        await _audit_tool(user, request_id, tool_name, "error", price_level)
        raise

    try:
        await _audit_usage(user, request_id, tool_name, price_level, debit["amount"], "completed")
        await _audit_tool(user, request_id, tool_name, "success", price_level)
    except (Exception, asyncio.CancelledError):
        await refund(user, debit["id"], request_id=request_id)
        raise
    return output


async def _audit_usage(
    user: Identity,
    request_id: UUID,
    intent: str,
    complexity: str,
    amount: int,
    status: str,
) -> None:
    await log_event(
        request_id=request_id,
        user_id=user.user_id,
        company_id=user.company_id,
        role=user.role.value,
        event_type="credit_usage",
        action=intent,
        result="success" if status == "completed" else "error",
        details={
            "status": status,
            "module": INTENT_MODULE[intent],
            "intent": intent,
            "complexity": complexity,
            "customer_credits_charged": amount if status == "completed" else 0,
        },
    )


async def _audit_tool(
    user: Identity,
    request_id: UUID,
    tool_name: str,
    result: str,
    price_level: str,
) -> None:
    await log_event(
        request_id=request_id,
        user_id=user.user_id,
        company_id=user.company_id,
        role=getattr(user.role, "value", str(user.role)),
        event_type="tool_call",
        action=tool_name,
        result=result,
        details={
            "tool_name": tool_name,
            "result": result,
            "price_level": price_level,
        },
    )
