"""Tool: Search active company policies."""

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from app import policies
from app.auth import Identity
from app.policies.catalog import format_catalog, policy_code
from app.policies.documents import SECTION_HEADING
from app.policies.query import is_pdf_policy_count_question, is_policy_catalog_question


PRICE_LEVEL = "Standard"


class SearchPoliciesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    top_k: Annotated[int, Field(strict=True, gt=0, le=50)] = 5


def validate_inputs(inputs: dict[str, Any]) -> SearchPoliciesInput:
    return SearchPoliciesInput.model_validate(inputs)


async def run(
    user: Identity,
    inputs: SearchPoliciesInput,
) -> dict[str, Any]:
    if is_policy_catalog_question(inputs.question):
        active = await policies.active_policy_catalog(user)
        return {
            "found": bool(active),
            "answer": format_catalog(active),
            "sources": [{
                "policy_id": policy.get("policy_code") or policy_code(policy["file_name"], policy["policy_name"]) or policy["policy_id"],
                "policy_name": policy["policy_name"],
                "version": policy["version"],
                "page_number": None,
            } for policy in active],
            "results": [],
        }

    if is_pdf_policy_count_question(inputs.question):
        pdfs = await policies.active_pdf_policies(user)
        if not pdfs:
            return {
                "found": False,
                "answer": "No active PDF policy is available for your company.",
                "sources": [],
                "results": [],
            }
        if len(pdfs) > 1:
            return {
                "found": False,
                "answer": "More than one active PDF is available. Please name the PDF or policy.",
                "sources": [],
                "results": [],
            }
        pdf = pdfs[0]
        return {
            "found": True,
            "answer": (
                f"{pdf['file_name']} is registered as one active policy document: "
                f"{pdf['policy_name']}."
                + (
                    f" It has {pdf['section_count']} numbered sections."
                    if pdf["section_count"] else ""
                )
            ),
            "sources": [{
                "policy_name": pdf["policy_name"],
                "version": pdf["version"],
                "page_number": None,
            }],
            "results": [],
        }

    matches = await policies.search_policies(
        user,
        inputs.question,
        inputs.top_k,
    )
    if not matches:
        empty_index = await policies.active_chunk_count(user) == 0
        return {
            "found": False,
            "message": "The HR policy knowledge base is empty." if empty_index else "No source found",
            "results": [],
        }

    return {
        "found": True,
        "results": [
            {
                "text": match["text"],
                "chunk_id": match.get("chunk_id"),
                "source": {
                    "policy_id": match["policy_id"],
                    "policy_code": match.get("policy_code"),
                    "policy_name": match["policy_name"],
                    "version": match["version"],
                    "page_number": match["page_number"],
                    "section": (heading.group().strip() if (heading := SECTION_HEADING.search(match["text"])) else None),
                },
            }
            for match in matches
        ],
    }
