"""Fetch count and rows from the mock HCM backend."""

from typing import Any

import httpx

from app.auth import Identity
from app.config import get_settings
from app.exports.catalog import COLUMNS, ExportDenied


class ExportBackendError(RuntimeError):
    pass


async def _request(user: Identity, dataset: str, filters: dict[str, Any], path: str) -> dict:
    if not user._backend_token:
        raise ExportBackendError("Verified backend token is unavailable")
    settings = get_settings()
    try:
        async with httpx.AsyncClient(
            base_url=str(settings.backend_base_url),
            timeout=settings.export_backend_timeout_seconds,
        ) as client:
            response = await client.post(
                f"/exports/{dataset}/{path}",
                headers={"Authorization": f"Bearer {user._backend_token}"},
                json={"filters": filters},
            )
        if response.status_code == 403:
            raise ExportDenied("You don't have access to this data")
        response.raise_for_status()
        payload = response.json()
    except ExportDenied:
        raise
    except (httpx.HTTPError, ValueError) as error:
        raise ExportBackendError("Export data is unavailable") from error
    if not isinstance(payload, dict):
        raise ExportBackendError("Export backend returned invalid data")
    return payload


async def fetch_count(user: Identity, dataset: str, filters: dict[str, Any]) -> dict:
    payload = await _request(user, dataset, filters, "count")
    if (type(payload.get("count")) is not int or payload["count"] < 0
        or payload.get("columns") != list(COLUMNS[dataset])):
        raise ExportBackendError("Export backend returned invalid count")
    return {"count": payload["count"], "columns": payload["columns"]}


async def fetch_rows(user: Identity, dataset: str, filters: dict[str, Any]) -> list[dict]:
    payload = await _request(user, dataset, filters, "rows")
    rows = payload.get("rows")
    columns = set(COLUMNS[dataset])
    if (not isinstance(rows, list) or any(
        not isinstance(row, dict) or set(row) != columns
        or any(type(value) not in (str, int) for value in row.values())
        for row in rows
    )):
        raise ExportBackendError("Export backend returned invalid rows")
    return rows
