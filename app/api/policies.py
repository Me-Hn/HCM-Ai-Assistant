"""HTTP routes for policy administration and file access."""

from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Path, Request, Response, UploadFile

from app import policies
from app.auth import Action, Identity, require
from app.config import get_settings


router = APIRouter()


@router.post("/policies/upload")
async def upload_policy_route(
    request: Request,
    name: Annotated[str, Form(min_length=1)],
    file: Annotated[UploadFile, File()],
    user: Annotated[Identity, Depends(require(Action.MANAGE_POLICIES))],
) -> dict:
    settings = get_settings()
    content = await file.read(settings.policy_max_file_bytes + 1)
    upload = policies.PolicyUpload(
        file_name=file.filename or "",
        content_type=file.content_type or "",
        content=content,
    )
    return await policies.upload_policy(
        user,
        user.company_id,
        name,
        upload,
        request_id=request.state.request_id,
    )


@router.post("/policies/{policy_id}/activate")
async def activate_policy_route(
    request: Request,
    policy_id: Annotated[UUID, Path()],
    user: Annotated[Identity, Depends(require(Action.MANAGE_POLICIES))],
) -> dict:
    return await policies.activate_policy(
        user,
        str(policy_id),
        request_id=request.state.request_id,
    )


@router.get("/policies")
async def list_policies_route(
    response: Response,
    user: Annotated[Identity, Depends(require(Action.BROWSE_POLICY_LIBRARY))],
) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    return await policies.list_policies(user)


@router.get("/policies/{policy_id}/file")
async def download_policy_route(
    policy_id: Annotated[UUID, Path()],
    user: Annotated[Identity, Depends(require(Action.BROWSE_POLICY_LIBRARY))],
) -> Response:
    document = await policies.get_policy_document(user, str(policy_id))
    file_name = quote(document["file_name"], safe="")
    return Response(
        content=document["content"],
        media_type=document["file_type"],
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{file_name}",
            "Cache-Control": "no-store",
        },
    )
