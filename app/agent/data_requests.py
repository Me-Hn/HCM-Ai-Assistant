"""Recognize small, explicit list requests for the supported datasets."""

import re
from dataclasses import dataclass


POLICY_TOPIC = re.compile(r"\b(?:policy|policies|handbook|leave|vacation|sick|attendance|salary|payroll|bonus|deduction|appraisal|probation|overtime|promotion|resignation|reimbursement|benefits?|allowances?)\b")


@dataclass(frozen=True)
class DataRequest:
    dataset: str
    filters: dict[str, str | int]
    format: str | None
    needs_filter: bool = False
    count_only: bool = False


def _format(text: str) -> str | None:
    lowered = text.casefold()
    if re.search(r"\b(?:excel|xlsx)\b", lowered):
        return "excel"
    if re.search(r"\bcsv\b", lowered):
        return "csv"
    if re.search(r"\bpdf\b", lowered):
        return "pdf"
    if re.search(r"\b(?:docx|word document|word file)\b", lowered):
        return "docx"
    if re.search(r"\b(?:table|shown? here|on.screen)\b", lowered):
        return "table"
    return None


def _normalize_record_words(text: str) -> str:
    """Normalize common role/data typos before intent matching, not stored names."""
    aliases = {
        "emloyee": "employee", "emplyee": "employee", "emloyees": "employees",
        "compnay": "company", "compnies": "companies",
        "credts": "credits", "credtis": "credits", "balnce": "balance",
        "inactiavte": "inactive", "inactvate": "inactive",
        "deactiavte": "deactivate", "deactiavted": "deactivated",
    }
    return re.sub(r"\b[a-z]+\b", lambda match: aliases.get(match.group(), match.group()), text.casefold())


def looks_like_record_question(question: str) -> bool:
    """Keep application-record questions out of the policy knowledge base."""
    source = _normalize_record_words(question)
    if POLICY_TOPIC.search(source):
        return False
    return bool(re.search(r"\b(?:employees?|compan(?:y|ies)|credits?|balance|deactivat\w*|inactiv\w*|access)\b", source))


def parse_data_request(question: str, prior_user_question: str | None = None) -> DataRequest | None:
    lowered = _normalize_record_words(question)
    format_name = _format(lowered)
    if prior_user_question and len(lowered.split()) <= 8:
        prior = parse_data_request(prior_user_question)
        if (prior and prior.dataset == "company_employees" and "company_name" not in prior.filters
            and not format_name and re.fullmatch(r"[a-z0-9][a-z0-9 &'_-]{0,99}", lowered.strip())):
            return DataRequest(prior.dataset, {"company_name": " ".join(lowered.split())},
                               prior.format, prior.needs_filter, prior.count_only)
    source = lowered
    if (format_name and prior_user_question and len(lowered.split()) <= 4
        and not any(term in lowered for term in ("credit", "balance", "lead", "employee"))):
        source = _normalize_record_words(prior_user_question)

    access_question = bool(re.search(r"\b(?:deactivat\w*|inactiv\w*|activat\w*|active|disabled|enabled|no access|not\s+(?:have\s+)?access|without access|cannot access|can't access|(?:have|has)\s+access|cannot use|can't use)\b", source))
    access_subject = "employee_access" if re.search(r"\bemployees?\b", source) else "company_access" if re.search(r"\bcompan(?:y|ies)\b", source) else None
    record_question = access_question or bool(re.search(r"\b(?:credits?|balance|remaining|available|used|consumed|assigned|allocation)\b", source)) or bool(
        access_subject == "employee_access" and re.search(r"\b(?:information|details|records?|which|who|find)\b", source)
    )
    if record_question and access_subject and not POLICY_TOPIC.search(source):
        filters: dict[str, str | int] = {}
        if access_question:
            filters["access_status"] = "inactive" if re.search(r"\b(?:deactivat\w*|inactiv\w*|disabled|no access|not\s+(?:have\s+)?access|without access|cannot access|can't access|cannot use|can't use)\b", source) else "active"
        company = re.search(
            r"\b(company\s+[a-z0-9][a-z0-9 &'_-]*?)\s*(?=[?.!,]|$|\b(?:give|show|list|export|download|create|make|prepare|generate|pdf|docx|word|excel|csv|file|report|spreadsheet|table|and|or|deactivat\w*|inactiv\w*|activat\w*|active|access|credits?|balance|pool)\b)",
            source,
        )
        if company and not re.match(r"company\s+(?:is|has|have|with|without|not|no)\b", company.group(1)):
            filters["company_name"] = " ".join(company.group(1).split())
        if access_subject == "employee_access":
            named = re.search(r"\bemployees?\s+(?:(?:named|called)\s+)?([a-z][a-z'-]*(?:\s+[a-z][a-z'-]*){0,2}?)\s*(?=[?.!,]|$|\b(?:has|have|is|are|with|in|from|credits?|balance|access|that|who|which|now)\b)", source)
            if named and named.group(1).split()[0] not in {"this", "that", "the", "a", "an", "who", "which", "with", "has", "have", "is", "are", "in", "from", "now"}:
                filters["name_contains"] = named.group(1).strip()
            elif prior_user_question and re.search(r"\b(?:this|that|the)\s+employee\b", source):
                prior = parse_data_request(prior_user_question)
                if prior and prior.dataset == "employee_access" and "name_contains" in prior.filters:
                    filters["name_contains"] = prior.filters["name_contains"]
        threshold = re.search(r"(?:less than|under|below|<)\s*(\d+)\s*(?:credits?)?", source)
        if threshold:
            filters["credits_lt"] = int(threshold.group(1))
        count_only = bool(re.search(r"\b(?:how many|count)\b", source)) and not bool(re.search(r"\b(?:credits?|balance)\b", source)) and not bool(
            re.search(r"\b(?:list|show|export|download|create|make|prepare|generate|file|report|spreadsheet|table|csv|excel|pdf|docx|word)\b", source)
        )
        return DataRequest(access_subject, filters, format_name, count_only=count_only)

    if POLICY_TOPIC.search(source) and not re.search(r"\bleave balances?\b", source):
        return None

    roster = (re.search(r"\bemployees?\b", source)
              and re.search(r"\b(?:how many|count|list|show|working|employed|export|download|create|make|prepare|generate|file|report|spreadsheet)\b", source)
              and not re.search(r"\b(?:policy|policies|leave)\b", source)
              and "credit" not in source)
    company_listing = (re.search(r"\bcompan(?:y|ies)\b", source)
                       and re.search(r"\b(?:how many|count|list|show|working|registered)\b", source)
                       and not re.search(r"\b(?:policy|policies|leave|credit)\b", source))
    if re.search(r"\b(?:how many|count)\b", source) and not (roster or company_listing):
        return None
    if re.search(r"\bcompan(?:y|ies)\b", source) and "credit" in source:
        dataset = "company_credits"
    elif re.search(r"\bemployees?\b", source) and "credit" in source:
        dataset = "employee_credits"
    elif roster:
        dataset = "company_employees"
    elif company_listing:
        dataset = "company_directory"
    elif "leave balance" in source or "leave balances" in source:
        dataset = "leave_balances"
    elif "follow up leads" in source or "follow-up leads" in source:
        dataset = "follow_up_leads"
    else:
        return None

    if not re.search(r"\b(?:list|show|export|download|table|csv|excel|pdf|docx|word|all|companies|employees|team|leads|how many|count)\b", source):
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
    if dataset == "company_employees":
        company = re.search(
            r"\b(company\s+[a-z0-9][a-z0-9 &'_-]*?)\s*(?=[?.!,]|$|\b(?:give|show|list|export|download|create|make|prepare|generate|pdf|docx|word|excel|csv|file|report|spreadsheet|table|and|or)\b)",
            source,
        )
        if company:
            filters["company_name"] = " ".join(company.group(1).split())
    count_only = dataset in {"company_employees", "company_directory"} and bool(re.search(r"\b(?:how many|count)\b", source)) and not bool(
        re.search(r"\b(?:list|show|export|download|create|make|prepare|generate|file|report|spreadsheet|table|csv|excel|pdf|docx|word)\b", source)
    )
    return DataRequest(dataset, filters, format_name, "low credits" in source and not threshold, count_only)
