"""Authenticated count, job, status, and download routes."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth import Action, Identity, require
from app.exports.backend import ExportBackendError
from app.exports.catalog import ExportDenied, ExportInputError
from app.exports.service import (
    ExportLimitError, ExportNotFound, count_rows, create_job, get_job, get_status,
)


router = APIRouter(prefix="/exports", tags=["exports"])


class CountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str
    filters: dict[str, Any] = Field(default_factory=dict)


class JobRequest(CountRequest):
    format: Literal["table", "csv", "excel", "pdf", "docx"]


def _safe_error(error: Exception) -> HTTPException:
    if isinstance(error, ExportDenied):
        return HTTPException(403, "You don't have access to this data")
    if isinstance(error, ExportNotFound):
        return HTTPException(404, str(error))
    if isinstance(error, ExportLimitError):
        return HTTPException(413, str(error))
    if isinstance(error, ExportInputError):
        return HTTPException(422, str(error))
    return HTTPException(503, "Export service is unavailable")


@router.post("/count")
async def count_export_rows(
    body: CountRequest,
    user: Annotated[Identity, Depends(require(Action.EXPORT_DATA))],
) -> dict:
    try:
        return await count_rows(user, body.dataset, body.filters)
    except (ExportDenied, ExportInputError, ExportBackendError) as error:
        raise _safe_error(error) from error


@router.post("/jobs")
async def start_export_job(
    body: JobRequest,
    user: Annotated[Identity, Depends(require(Action.EXPORT_DATA))],
) -> dict:
    try:
        return await create_job(user, body.dataset, body.filters, body.format)
    except (ExportDenied, ExportInputError, ExportLimitError, ExportBackendError, ValueError) as error:
        raise _safe_error(error) from error


@router.get("/jobs/{job_id}")
async def export_job_status(
    job_id: UUID,
    user: Annotated[Identity, Depends(require(Action.EXPORT_DATA))],
) -> dict:
    try:
        return get_status(user, job_id)
    except ExportNotFound as error:
        raise _safe_error(error) from error


@router.get("/jobs/{job_id}/content")
async def export_content(
    job_id: UUID,
    user: Annotated[Identity, Depends(require(Action.EXPORT_DATA))],
) -> Response:
    try:
        job = get_job(user, job_id)
    except ExportNotFound as error:
        raise _safe_error(error) from error
    if job.status != "complete" or job.content is None or job.media_type is None:
        raise HTTPException(409, "Export is not ready")
    disposition = "inline" if job.format == "table" else "attachment"
    return Response(
        content=job.content,
        media_type=job.media_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'{disposition}; filename="{job.filename}"',
            "Content-Security-Policy": "default-src 'none'",
        },
    )
