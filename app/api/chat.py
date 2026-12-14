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

from app.auth import Action, Identity, require
from app.agent.answering import (
    MAX_POLICY_PASSAGES,
    AnswerGenerationError,
    generate_grounded_answer,
)
from app.agent.classification import classify_question
from app.agent.data_requests import DataRequest, parse_data_request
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
from app.exports.backend import ExportBackendError
from app.exports.catalog import ExportDenied, ExportInputError
from app.exports.service import ExportLimitError
from app.credits import CreditNotFound, InsufficientCredits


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

    started = monotonic()
    previous_question = next(
        (message.content for message in reversed(body.history) if message.role == "user"), None
    )
    data_request = parse_data_request(body.question, previous_question)
    if data_request is not None:
        return await _answer_data_request(user, data_request)
    question = body.question[:1000]
    if previous_question and classify_question(question).status == "supported":
        question = rewrite_follow_up(question, previous_question)
    classification = classify_question(question)
    logger.debug("rag question=%r normalized=%r intent=%s confidence=%.2f status=%s", body.question, normalize_question(question), classification.rag_intent, classification.confidence, classification.status)
    if classification.status == "identity":
        logger.debug("rag final_route=identity latency_ms=%.1f", (monotonic() - started) * 1000)
        return {"answer": _identity_answer(user), "sources": [], "status": "identity"}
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
    if request.format is None:
        return {"answer": "Do you want this as Excel, PDF, CSV, or shown here?", "sources": []}
    inputs = {"dataset": request.dataset, "filters": request.filters}
    try:
        counted = await run_tool(user, "count_export_rows", inputs)
        if counted["count"] == 0:
            return {"answer": "No results found for that filter.", "sources": []}
        if request.format == "table" and counted["count"] > 50:
            return {"answer": f"Found {counted['count']} rows. Please choose Excel, PDF, or CSV for a file.", "sources": []}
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

    label = "table" if request.format == "table" else f"{request.format.upper()} file"
    if status["status"] == "complete":
        answer = f"Found {status['count']} rows. Your {label} is ready."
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
