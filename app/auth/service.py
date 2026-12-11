"""Resolve a user identity through the HCM backend."""

import httpx
from fastapi import HTTPException, status
from pydantic import BaseModel, PrivateAttr, ValidationError

from app.config import get_settings
from app.auth.roles import Role


class Identity(BaseModel):
    """Identity confirmed by the HCM backend."""

    user_id: str
    company_id: str
    role: Role
    display_name: str | None = None
    team_id: str | None = None
    _backend_token: str | None = PrivateAttr(default=None)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Identity):
            return NotImplemented
        return self.model_dump() == other.model_dump()


async def get_identity(
    token: str | None,
    client: httpx.AsyncClient | None = None,
) -> Identity:
    """Verify a token with ``GET /me`` and return its confirmed identity."""

    if not token or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token is required",
        )

    headers = {"Authorization": f"Bearer {token.strip()}"}

    try:
        if client is not None:
            response = await client.get("/me", headers=headers)
        else:
            settings = get_settings()
            async with httpx.AsyncClient(
                base_url=str(settings.backend_base_url),
                timeout=5.0,
            ) as backend_client:
                response = await backend_client.get("/me", headers=headers)
    except httpx.RequestError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity service is unavailable",
        ) from error

    if response.status_code == status.HTTP_401_UNAUTHORIZED:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_response_detail(response, "Authentication token is invalid"),
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Identity service rejected the request",
        )

    try:
        identity = Identity.model_validate(response.json())
        identity._backend_token = token.strip()
        return identity
    except (ValueError, ValidationError) as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Identity service returned an invalid response",
        ) from error


def _response_detail(response: httpx.Response, fallback: str) -> str:
    """Read a safe error message from a backend response."""

    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return fallback
    return detail if isinstance(detail, str) and detail else fallback
