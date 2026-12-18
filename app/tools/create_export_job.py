"""Create a scoped table or file export job."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.auth import Identity
from app.exports.service import create_job


class CreateExportJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str
    filters: dict[str, Any] = Field(default_factory=dict)
    format: Literal["table", "csv", "excel", "pdf", "docx"]


def validate_inputs(inputs: dict[str, Any]) -> CreateExportJobInput:
    return CreateExportJobInput.model_validate(inputs)


async def run(user: Identity, inputs: CreateExportJobInput) -> dict:
    return await create_job(user, inputs.dataset, inputs.filters, inputs.format)
