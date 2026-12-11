"""Read an export job's status without reading its rows."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.auth import Identity
from app.exports.service import get_status


class GetExportStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: UUID


def validate_inputs(inputs: dict) -> GetExportStatusInput:
    return GetExportStatusInput.model_validate(inputs)


async def run(user: Identity, inputs: GetExportStatusInput) -> dict:
    return get_status(user, inputs.job_id)
