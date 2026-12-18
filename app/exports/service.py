"""Build exports without returning data rows to the agent."""

import asyncio
import csv
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from io import BytesIO, StringIO
from typing import Any
from uuid import UUID, uuid4

from app.audit import log_event
from app.auth import Identity, Role
from app.credits import InsufficientCredits, charge, check_amount, refund
from app.exports.backend import ExportBackendError, fetch_count, fetch_rows
from app.exports.catalog import COLUMNS, ExportDenied, ExportInputError, validate_query
from app.exports.settings import ExportSettings, read_export_settings


class ExportLimitError(ValueError):
    pass


class ExportNotFound(LookupError):
    pass


@dataclass
class ExportJob:
    id: UUID
    user_id: str
    company_id: str
    team_id: str | None
    role: str
    dataset: str
    format: str
    count: int
    columns: list[str]
    expires_at: datetime
    filters: dict[str, Any] = field(default_factory=dict)
    status: str = "queued"
    content: bytes | None = None
    media_type: str | None = None
    filename: str | None = None
    task: asyncio.Task | None = field(default=None, repr=False)


_JOBS: dict[UUID, ExportJob] = {}
_TTL = timedelta(minutes=15)
logger = logging.getLogger(__name__)


async def count_rows(user: Identity, dataset: str, filters: dict[str, Any]) -> dict:
    clean = validate_query(user, dataset, filters)
    return await fetch_count(user, dataset, clean)


async def create_job(
    user: Identity, dataset: str, filters: dict[str, Any], format_name: str,
) -> dict:
    request_id = uuid4()
    if format_name not in {"table", "csv", "excel", "pdf", "docx"}:
        raise ExportInputError("Format is not supported")
    try:
        clean = validate_query(user, dataset, filters)
        counted = await fetch_count(user, dataset, clean)
        settings = await read_export_settings()
        count = counted["count"]
        if count == 0:
            await _audit(user, request_id, dataset, format_name, "success", "empty", 0)
            return {"status": "empty", **counted}
        limit = min(settings.table_row_limit, 50) if format_name == "table" else settings.file_row_limit
        if count > limit:
            await _audit(user, request_id, dataset, format_name, "denied", "row_limit", count)
            if format_name == "table":
                return {"status": "too_many_rows", "suggest_file": True, **counted}
            raise ExportLimitError("Export exceeds the configured row limit")
        if user.role is not Role.PRODUCT_OWNER and not check_amount(user, settings.price_for(format_name)):
            await _audit(user, request_id, dataset, format_name, "denied", "credits", count)
            raise InsufficientCredits("Not enough credits")
        job = ExportJob(
            id=request_id,
            user_id=user.user_id,
            company_id=user.company_id,
            team_id=user.team_id,
            role=user.role.value,
            dataset=dataset,
            format=format_name,
            count=count,
            columns=counted["columns"],
            expires_at=datetime.now(timezone.utc) + _TTL,
            filters=clean,
        )
        await _audit(user, request_id, dataset, format_name, "success", "queued", count)
        _prune_expired()
        _JOBS[job.id] = job
        job.task = asyncio.create_task(_build(job, user, clean, settings))
        asyncio.get_running_loop().call_later(_TTL.total_seconds(), _expire_job, job.id)
        return {"job_id": str(job.id), "status": "queued", **counted}
    except ExportDenied:
        await _audit(user, request_id, dataset, format_name, "denied", "permission", None)
        raise
    except (InsufficientCredits, ExportLimitError):
        raise
    except Exception:
        await _audit(user, request_id, dataset, format_name, "error", "failed", None)
        raise


async def _build(
    job: ExportJob, user: Identity, filters: dict[str, Any], settings: ExportSettings,
) -> None:
    charge_id: str | None = None
    try:
        rows = await fetch_rows(user, job.dataset, filters)
        if len(rows) != job.count:
            raise ExportBackendError("Rows changed after the count")
        content, media_type, filename = _render(job, rows)
        level = "Standard" if job.format == "table" else "Complex"
        if user.role is not Role.PRODUCT_OWNER:
            debit = await charge(
                user, "create_export_job", level,
                request_id=job.id, amount_override=settings.price_for(job.format),
            )
            charge_id = debit["id"]
        await _audit(user, job.id, job.dataset, job.format, "success", "complete", job.count)
        job.content = content
        job.media_type = media_type
        job.filename = filename
        job.status = "complete"
    except (Exception, asyncio.CancelledError):
        job.status = "failed"
        if charge_id is not None:
            try:
                await refund(user, charge_id, request_id=job.id)
            except Exception:
                logger.exception("Could not confirm refund for export %s", job.id)
        try:
            await _audit(user, job.id, job.dataset, job.format, "error", "failed", job.count)
        except Exception:
            pass


def _safe_cell(value: str | int) -> str | int:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _render(job: ExportJob, rows: list[dict]) -> tuple[bytes, str, str]:
    columns = job.columns
    if job.format == "table":
        headings = "".join(f"<th>{escape(column)}</th>" for column in columns)
        body = "".join(
            "<tr>" + "".join(f"<td>{escape(str(row[column]))}</td>" for column in columns) + "</tr>"
            for row in rows
        )
        html = f"<!doctype html><html><head><meta charset='utf-8'><title>Export table</title></head><body><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></body></html>"
        return html.encode("utf-8"), "text/html; charset=utf-8", "table.html"
    if job.format == "csv":
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(columns)
        writer.writerows([_safe_cell(row[column]) for column in columns] for row in rows)
        return output.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", f"{job.dataset}.csv"
    if job.format == "excel":
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Export"
        sheet.append(columns)
        for row in rows:
            sheet.append([_safe_cell(row[column]) for column in columns])
        output = BytesIO()
        workbook.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"{job.dataset}.xlsx"

    if job.format == "docx":
        from docx import Document

        document = Document()
        document.add_heading("HCM AI Assistant report", level=1)
        table = document.add_table(rows=1, cols=len(columns))
        for index, column in enumerate(columns):
            table.rows[0].cells[index].text = column
        for row in rows:
            cells = table.add_row().cells
            for index, column in enumerate(columns):
                cells[index].text = str(row[column])
        output = BytesIO()
        document.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", f"{job.dataset}.docx"

    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    output = BytesIO()
    document = SimpleDocTemplate(output)
    style = getSampleStyleSheet()["BodyText"]
    cells = [[Paragraph(escape(column), style) for column in columns]]
    cells.extend([Paragraph(escape(str(row[column])), style) for column in columns] for row in rows)
    table = Table(cells, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
    ]))
    document.build([table])
    return output.getvalue(), "application/pdf", f"{job.dataset}.pdf"


def get_job(user: Identity, job_id: UUID) -> ExportJob:
    job = _JOBS.get(job_id)
    if (job is None or job.user_id != user.user_id
        or job.company_id != user.company_id or job.team_id != user.team_id
        or job.role != user.role.value):
        raise ExportNotFound("Export job was not found")
    try:
        validate_query(user, job.dataset, job.filters)
    except (ExportDenied, ExportInputError) as error:
        raise ExportNotFound("Export job was not found") from error
    if datetime.now(timezone.utc) >= job.expires_at:
        _JOBS.pop(job_id, None)
        raise ExportNotFound("Export job has expired")
    return job


def _prune_expired() -> None:
    now = datetime.now(timezone.utc)
    for job_id, job in list(_JOBS.items()):
        if job.expires_at <= now and (job.task is None or job.task.done()):
            _JOBS.pop(job_id, None)


def _expire_job(job_id: UUID) -> None:
    job = _JOBS.pop(job_id, None)
    if job is not None and job.task is not None and not job.task.done():
        job.task.cancel()


def get_status(user: Identity, job_id: UUID) -> dict:
    job = get_job(user, job_id)
    result = {"job_id": str(job.id), "status": job.status, "count": job.count, "columns": job.columns}
    if job.status == "complete":
        result["download_url"] = f"/exports/jobs/{job.id}/content"
        result["expires_at"] = job.expires_at.isoformat()
    if job.status == "failed":
        result["message"] = "Export failed. Please try again."
    return result


async def _audit(
    user: Identity, request_id: UUID, dataset: str, format_name: str,
    result: str, status: str, count: int | None,
) -> None:
    await log_event(
        request_id=request_id,
        user_id=user.user_id,
        company_id=user.company_id,
        role=user.role.value,
        event_type="export",
        action=dataset,
        result=result,
        details={"format": format_name, "status": status, "row_count": count},
    )
