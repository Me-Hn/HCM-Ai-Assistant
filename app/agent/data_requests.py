"""Recognize small, explicit list requests for the supported datasets."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DataRequest:
    dataset: str
    filters: dict[str, str | int]
    format: str | None
    needs_filter: bool = False


def _format(text: str) -> str | None:
    lowered = text.casefold()
    if re.search(r"\b(?:excel|xlsx)\b", lowered):
        return "excel"
    if re.search(r"\bcsv\b", lowered):
        return "csv"
    if re.search(r"\bpdf\b", lowered):
        return "pdf"
    if re.search(r"\b(?:table|shown? here|on.screen)\b", lowered):
        return "table"
    return None


def parse_data_request(question: str, prior_user_question: str | None = None) -> DataRequest | None:
    lowered = question.casefold()
    format_name = _format(lowered)
    source = lowered
    if (format_name and prior_user_question and len(lowered.split()) <= 4
        and not any(term in lowered for term in ("credit", "balance", "lead"))):
        source = prior_user_question.casefold()

    if re.search(r"\b(?:how many|count)\b", source):
        return None
    if re.search(r"\bcompan(?:y|ies)\b", source) and "credit" in source:
        dataset = "company_credits"
    elif re.search(r"\bemployees?\b", source) and "credit" in source:
        dataset = "employee_credits"
    elif "leave balance" in source or "leave balances" in source:
        dataset = "leave_balances"
    elif "follow up leads" in source or "follow-up leads" in source:
        dataset = "follow_up_leads"
    else:
        return None

    if not re.search(r"\b(?:list|show|export|download|table|csv|excel|pdf|all|companies|employees|team|leads)\b", source):
        return None
    filters: dict[str, str | int] = {}
    threshold = re.search(r"(?:less than|under|below|<)\s*(\d+)\s*(?:credits?|days?)?", source)
    if threshold:
        if dataset in {"company_credits", "employee_credits"}:
            filters["credits_lt"] = int(threshold.group(1))
        elif dataset == "leave_balances":
            filters["balance_lt"] = int(threshold.group(1))
    if dataset == "leave_balances":
        leave_type = re.search(r"\b(annual|sick)\s+leave\b", source)
        if leave_type:
            filters["leave_type"] = leave_type.group(1)
    if dataset == "follow_up_leads":
        status = re.search(r"\b(pending|open)\s+(?:follow[ -]up\s+)?leads\b", source)
        if status:
            filters["status"] = status.group(1)
    return DataRequest(dataset, filters, format_name, "low credits" in source and not threshold)
