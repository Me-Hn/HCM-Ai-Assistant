
"""Return only a dataset's count and column names."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.auth import Identity
from app.exports.service import count_rows


class CountExportRowsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str
    filters: dict[str, Any] = Field(default_factory=dict)


def validate_inputs(inputs: dict[str, Any]) -> CountExportRowsInput:
    return CountExportRowsInput.model_validate(inputs)


async def run(user: Identity, inputs: CountExportRowsInput) -> dict:
    return await count_rows(user, inputs.dataset, inputs.filters)
