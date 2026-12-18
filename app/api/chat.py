"""Grounded policy question endpoint for the dashboard chat."""

from typing import Annotated, Literal
import asyncio
from uuid import UUID
import logging
import json
from pathlib import Path
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.auth import Action, Identity, Role, require
from app.agent.answering import (
    MAX_POLICY_PASSAGES,
    AnswerGenerationError,
    generate_grounded_answer,
)
from app.agent.classification import classify_question
from app.agent.data_requests import DataRequest, looks_like_record_question, parse_data_request
from app.config import get_settings
from app.policies.query import normalize_question, rewrite_follow_up
from app.audit import log_event
from app.tools.runner import (
    ToolCallLimitError,
    ToolCreditError,
    ToolError,
    ToolPermissionError,
    ToolTimeoutError,
    ToolUnavailableError,
    run_tool,
)
from app.exports.backend import ExportBackendError, fetch_rows
from app.exports.catalog import ExportDenied, ExportInputError
from app.exports.service import ExportLimitError
from app.credits import CreditNotFound, InsufficientCredits, get_companies, get_company_pools
from app.connectors import get_credit_connector


router = APIRouter()
logger = logging.getLogger(__name__)

MESSAGES = json.loads(Path(__file__).parents[1].joinpath("agent", "messages.json").read_text())
UNKNOWN_ANSWER = MESSAGES["no_source"]


class NoSupportedPolicyAnswer(RuntimeError):
    """Policy retrieval or generation could not support a billable answer."""


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str


class ChatQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    history: list[ChatMessage] = Field(default_factory=list)

    @field_validator("history")
    @classmethod
    def trim_history(cls, messages: list[ChatMessage]) -> list[ChatMessage]:
        return [message.model_copy(update={"content": message.content[:500]}) for message in messages[-4:]]


@router.post("/chat/ask")
async def ask_policy_question(
    body: ChatQuestion,
    user: Annotated[Identity, Depends(require(Action.ASK_POLICY_QUESTION))],
) -> dict:
    """Answer identity questions or search policies for the verified user."""

    connector = get_credit_connector()
    if user.role is not Role.PRODUCT_OWNER:
        company = connector.get_company(user.company_id)
        if company is None or company.get("active", True) is False:
            raise HTTPException(status_code=403, detail="AI Assistant access is deactivated for this company")
    account = connector.get_employee_balance(user.user_id)
    if account is not None and account.get("active", True) is False:
        raise HTTPException(status_code=403, detail="Your AI Assistant access has been deactivated. Your remaining credits were returned to the company. Please contact your company admin.")

    started = monotonic()
    previous_question = next(
        (message.content for message in reversed(body.history) if message.role == "user"), None
    )
    data_request = parse_data_request(body.question, previous_question)
    if data_request is not None:
        return await _answer_data_request(user, data_request)
    if (user.role is Role.EMPLOYEE
        and not any(word in body.question.casefold() for word in ("policy", "leave"))
        and ("my credit" in body.question.casefold() or "my balance" in body.question.casefold()
             or "credits do i have" in body.question.casefold())):
        if account is None:
            return {"answer": "No credit account is available for your login.", "sources": []}
        return {"answer": f"You have {account['balance']} credits available.", "sources": []}
    question = body.question[:1000]
    if previous_question and classify_question(question).status == "supported":
        question = rewrite_follow_up(question, previous_question)
    classification = classify_question(question)
    logger.debug("rag question=%r normalized=%r intent=%s confidence=%.2f status=%s", body.question, normalize_question(question), classification.rag_intent, classification.confidence, classification.status)
    if classification.status == "identity":
        logger.debug("rag final_route=identity latency_ms=%.1f", (monotonic() - started) * 1000)
        return {"answer": _identity_answer(user), "sources": [], "status": "identity"}
    if looks_like_record_question(body.question):
        return {"answer": "I can check employee credits and AI access, or company credits and AI access. Please name the employee or company, or ask for a list with the detail you need.", "sources": [], "status": "needs_clarification"}
    if classification.status not in {"supported", "catalog"}:
        logger.debug("rag final_route=%s latency_ms=%.1f", classification.status, (monotonic() - started) * 1000)
        return {"answer": MESSAGES[classification.status], "sources": [], "status": classification.status}

    try:
        result = await run_tool(
            user, "search_policies", {"question": question, "top_k": MAX_POLICY_PASSAGES},
            complete=lambda found, request_id: _complete_policy_answer(
                user, question, found, request_id
            ),
        )
    except NoSupportedPolicyAnswer as error:
        logger.debug("rag final_route=no_supported_answer latency_ms=%.1f", (monotonic() - started) * 1000)
        return {"answer": str(error) or UNKNOWN_ANSWER, "sources": []}
    except ToolCreditError as error:
        raise HTTPException(status_code=409, detail="Not enough credits") from error
    except (ToolTimeoutError, ToolUnavailableError) as error:
        raise HTTPException(status_code=503, detail="Policy search is unavailable") from error
    except ToolCallLimitError as error:
        raise HTTPException(status_code=429, detail="Too many requests") from error
    except ToolPermissionError as error:
        raise HTTPException(status_code=403, detail="You don't have access to this data") from error
    except ToolError as error:
        raise HTTPException(status_code=503, detail="Policy search failed") from error

    logger.debug("rag final_route=answer latency_ms=%.1f", (monotonic() - started) * 1000)
    return result


async def _answer_data_request(user: Identity, request: DataRequest) -> dict:
    if request.needs_filter:
        return {"answer": "What credit amount should I use for 'low credits'?", "sources": []}
    if request.dataset == "company_directory" and request.format is None:
        if user.role is not Role.PRODUCT_OWNER:
            return {"answer": "You don't have access to this data.", "sources": []}
        companies = sorted(get_companies(user),
                           key=lambda company: company["name"].casefold())
        if not companies:
            return {"answer": "No companies are registered yet.", "sources": []}
        count = len(companies)
        if request.count_only:
            return {"answer": f"{count} companies are registered.", "sources": []}
        names = "\n".join(f"{index}. {company['name']}" for index, company in enumerate(companies, 1))
        return {"answer": f"{count} companies are registered:\n\n{names}\n\nChoose a file format to download this list.",
                "sources": [], "offer": {"dataset": "company_directory", "filters": {}, "count": count}}
    if (request.dataset == "company_employees" and user.role is Role.PRODUCT_OWNER
        and "company_name" not in request.filters):
        return {"answer": "Which company should I use for the employee list?", "sources": []}
    if request.dataset in {"company_employees", "employee_access", "company_access"} and user.role is Role.CREDIT_MANAGER:
        try:
            own_company = get_company_pools(user)[0]
        except (CreditNotFound, IndexError):
            return {"answer": "Your company credit account could not be found.", "sources": []}
        requested = request.filters.get("company_name")
        if requested and requested.casefold() != own_company["name"].casefold():
            subject = "employee information" if request.dataset != "company_access" else "company information"
            return {"answer": f"You can only request {subject} for your own company.", "sources": []}
    inputs = {"dataset": request.dataset, "filters": request.filters}
    try:
        counted = await run_tool(user, "count_export_rows", inputs)
        if counted["count"] == 0:
            if request.dataset in {"employee_access", "company_access"}:
                subject = "employees" if request.dataset == "employee_access" else "companies"
                scope = f" with {request.filters['access_status']} AI Assistant access" if "access_status" in request.filters else ""
                return {"answer": f"No {subject}{scope} were found.", "sources": []}
            return {"answer": "No results found for that filter.", "sources": []}
        if request.count_only:
            if request.dataset in {"employee_access", "company_access"}:
                subject = ("employee" if request.dataset == "employee_access" else "company") + ("" if counted["count"] == 1 else "s")
                scope = f" with {request.filters['access_status']} AI Assistant access" if "access_status" in request.filters else ""
                return {"answer": f"{counted['count']} {subject}{scope} found.", "sources": []}
            noun = "companies are registered" if request.dataset == "company_directory" else "employees are working in the requested company"
            return {"answer": f"{counted['count']} {noun}.", "sources": []}
        if request.format is None:
            if request.dataset in {"employee_access", "company_access"}:
                subject = ("employee" if request.dataset == "employee_access" else "company") + ("" if counted["count"] == 1 else "s")
                status = request.filters.get("access_status")
                scope = f" with {status} AI Assistant access" if status else ""
                answer = f"{counted['count']} {subject}{scope} found."
                if counted["count"] <= 50:
                    rows = await fetch_rows(user, request.dataset, request.filters)
                    if len(rows) != counted["count"]:
                        raise ExportBackendError("Rows changed after the count")
                    names = [f"{row['employee_name']} ({row['company_name']}): {row['credits']} credits, {row['access_status']} AI access" if request.dataset == "employee_access" else f"{row['company_name']}: {row['credits']} credits in company pool, {row['access_status']} AI access" for row in rows]
                    answer += "\n\n" + "\n".join(f"{index}. {name}" for index, name in enumerate(names, 1))
                answer += "\n\nChoose PDF, Word document, or Excel spreadsheet to download the list."
            elif request.dataset == "company_employees":
                place = request.filters.get("company_name") or "your company"
                answer = f"{counted['count']} employees are working in {place}. Choose PDF, Word document, or Excel spreadsheet to download the list."
            else:
                answer = f"Found {counted['count']} rows. Choose a file format to download the result."
            return {
                "answer": answer,
                "sources": [],
                "offer": {**inputs, "count": counted["count"]},
            }
        if request.format == "table" and counted["count"] > 50:
            return {"answer": f"Found {counted['count']} rows. Please choose PDF, Word document, or Excel spreadsheet for a file.", "sources": [],
                    "offer": {**inputs, "count": counted["count"]}}
        started = await run_tool(user, "create_export_job", {**inputs, "format": request.format})
        if started["status"] == "too_many_rows":
            return {"answer": f"Found {started['count']} rows. Please choose a file format.", "sources": []}
        if started["status"] == "empty":
            return {"answer": "No results found for that filter.", "sources": []}
        await asyncio.sleep(0)
        status = await run_tool(user, "get_export_status", {"job_id": started["job_id"]})
    except (ExportDenied, ToolPermissionError):
        return {"answer": "You don't have access to this data.", "sources": []}
    except InsufficientCredits:
        return {"answer": "You need more credits to create this export.", "sources": []}
    except CreditNotFound:
        return {"answer": "No credit account is available for your login.", "sources": []}
    except ExportLimitError:
        return {"answer": "The result exceeds the configured file row limit.", "sources": []}
    except (ExportBackendError, ExportInputError, ToolTimeoutError):
        return {"answer": "The export failed. Please try again.", "sources": []}

    label = {"table": "table", "csv": "CSV file", "excel": "Excel spreadsheet",
             "pdf": "PDF report", "docx": "Word document"}[request.format]
    if status["status"] == "complete":
        answer = {"pdf": "🎉 Your PDF report is ready!", "docx": "😊 Your Word document is ready!",
                  "excel": "🎊 Your Excel spreadsheet is ready!"}.get(request.format,
                  f"Found {status['count']} rows. Your {label} is ready.")
    elif status["status"] == "failed":
        answer = "The export failed. Please try again."
    else:
        answer = f"Found {status['count']} rows. Your {label} is being prepared."
    return {"answer": answer, "sources": [], "export": {**status, "format": request.format}}


def _identity_answer(user: Identity) -> str:
    role = user.role.value.replace("_", " ")
    if user.display_name and user.display_name.strip():
        introduction = f"You're signed in as {user.display_name.strip()} ({role})."
    else:
        introduction = f"You're signed in with the {role} role. The identity service did not provide your name."
    return f"{introduction} Your user ID is {user.user_id} and your company ID is {user.company_id}."


async def _complete_policy_answer(
    user: Identity, question: str, result: dict, request_id: UUID,
) -> dict:
    if "answer" in result:
        return {"answer": result["answer"], "sources": result["sources"]}
    if not result["found"]:
        raise NoSupportedPolicyAnswer(result.get("message") if result.get("message") == "The HR policy knowledge base is empty." else "")
    matches = result["results"][:MAX_POLICY_PASSAGES]
    try:
        generated = await generate_grounded_answer(
            question, matches, tenant_id=user.company_id,
            request_id=request_id, user_id=user.user_id,
        )
    except AnswerGenerationError as error:
        raise HTTPException(status_code=503, detail="Policy answer generation is unavailable") from error

    if generated.provider_usage:
        await log_event(
            request_id=request_id,
            user_id=user.user_id,
            company_id=user.company_id,
            role=user.role.value,
            event_type="provider_usage",
            action="generate_grounded_answer",
            result="success",
            details=generated.provider_usage,
        )

    if not generated.supported:
        raise NoSupportedPolicyAnswer()

    sources = []
    seen = set()
    for source_id in generated.source_ids:
        source = matches[source_id - 1]["source"]
        citation = {
            "policy_name": source["policy_name"],
            "version": source["version"],
            "page_number": source["page_number"],
        }
        if source.get("policy_code"):
            citation["policy_id"] = source["policy_code"]
        if source.get("section"):
            citation["section"] = source["section"]
        key = (citation["policy_name"], citation["version"], citation["page_number"])
        if key not in seen:
            sources.append(citation)
            seen.add(key)
    labels = [f"{source['policy_id']}, {source.get('section', source['policy_name'])}" for source in sources if source.get("policy_id")]
    answer = generated.answer.strip()
    if labels:
        answer += " (" + "; ".join(labels) + ")"
    response = {
        "answer": answer,
        "sources": sources,
    }
    if get_settings().rag_debug:
        response["debug"] = {"retrieved_chunks": matches}
    return response
