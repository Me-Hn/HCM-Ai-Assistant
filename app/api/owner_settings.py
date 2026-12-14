"""Audited product owner controls for active models and Strong access."""

from decimal import Decimal
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.auth import Action, Identity, require
from app.config import get_settings
from app.connectors import get_credit_connector
from app.routing.company import CredentialConfigurationError, decrypt_key, encrypt_key
from app.routing.llm_client import _chat, _failure_reason, _provider_failure
from app.routing.router import ModelSetting


router = APIRouter(prefix="/owner/settings", tags=["owner settings"])
Owner = Annotated[Identity, Depends(require(Action.MANAGE_MODEL_SETTINGS))]


class ModelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["groq", "qwen", "openai_compatible", "gemini"]
    model_name: str = Field(min_length=1, max_length=200)
    input_price_per_1k: Decimal | None = Field(default=None, ge=0, le=1_000_000_000)
    output_price_per_1k: Decimal | None = Field(default=None, ge=0, le=1_000_000_000)


class CompanyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strong_allowed: bool
    auto_fallback: bool
    strong_for_personal_data: bool


class LightModelSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    light_model_id: int | None = Field(strict=True, gt=0)


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["groq", "qwen", "openai_compatible", "gemini"]
    display_name: str = Field(min_length=1, max_length=100)
    api_key: SecretStr


class ConnectionTest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_name: str = Field(min_length=1, max_length=200)


class AssignmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: int = Field(strict=True, gt=0)
    model_name: str = Field(min_length=1, max_length=200)
    fallback_max_complexity: Literal["simple", "medium", "complex"] | None = None


def _company_exists(company_id: str) -> None:
    if get_credit_connector().get_company(company_id) is None:
        raise HTTPException(status_code=404, detail="Company was not found")


def _model_name(value: str) -> str:
    name = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", name):
        raise HTTPException(status_code=422, detail="Invalid model ID")
    return name


def _encrypt_for_storage(key: str) -> bytes:
    try:
        return encrypt_key(key)
    except CredentialConfigurationError as error:
        raise HTTPException(status_code=503, detail="Provider credential encryption is not configured") from error


@router.get("/companies/{company_id}/routing")
async def get_company_routing(company_id: str, owner: Owner) -> dict:
    _company_exists(company_id)
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        connections = await (await connection.execute(
            """SELECT id, provider, display_name, key_suffix, status, updated_at
               FROM provider_connections WHERE company_id = %s ORDER BY id""",
            (company_id,),
        )).fetchall()
        assignments = await (await connection.execute(
            """SELECT a.tier, a.connection_id, a.model_name,
                      a.fallback_max_complexity, c.provider, c.display_name
               FROM company_model_assignments a
               JOIN provider_connections c ON c.id = a.connection_id
                    AND c.company_id = a.company_id
               WHERE a.company_id = %s ORDER BY a.tier""", (company_id,),
        )).fetchall()
        switches = await (await connection.execute(
            "SELECT strong_allowed, auto_fallback, strong_for_personal_data "
            "FROM company_settings WHERE company_id = %s", (company_id,),
        )).fetchone()
    configured = {row["tier"] for row in assignments}
    return {"company_id": company_id, "connections": connections,
            "assignments": assignments,
            "missing_tiers": sorted({"simple", "medium", "complex", "fallback"} - configured),
            "policy": switches or {"strong_allowed": False, "auto_fallback": False,
                                   "strong_for_personal_data": False}}


@router.post("/companies/{company_id}/connections", status_code=201)
async def add_connection(
    request: Request, company_id: str, body: ConnectionInput, owner: Owner,
) -> dict:
    _company_exists(company_id)
    name = body.display_name.strip()
    key = body.api_key.get_secret_value()
    if not name or not 8 <= len(key) <= 1000 or key != key.strip():
        raise HTTPException(status_code=422, detail="Invalid provider connection")
    encrypted = _encrypt_for_storage(key)
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            row = await (await connection.execute(
                """INSERT INTO provider_connections
                   (company_id, provider, display_name, encrypted_api_key, key_suffix)
                   VALUES (%s, %s, %s, %s, %s)
                   RETURNING id, provider, display_name, key_suffix, status, updated_at""",
                (company_id, body.provider, name, encrypted, key[-4:]),
            )).fetchone()
            await _audit(connection, request.state.request_id, owner, "add_provider_connection",
                         {"company_id": company_id, "connection_id": row["id"], "provider": body.provider})
    return row


@router.put("/companies/{company_id}/connections/{connection_id}")
async def update_connection(
    request: Request, company_id: str, connection_id: int,
    body: ConnectionInput, owner: Owner,
) -> dict:
    _company_exists(company_id)
    key = body.api_key.get_secret_value()
    if not 8 <= len(key) <= 1000 or key != key.strip() or not body.display_name.strip():
        raise HTTPException(status_code=422, detail="Invalid provider connection")
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            existing = await (await connection.execute(
                "SELECT provider FROM provider_connections WHERE id = %s AND company_id = %s",
                (connection_id, company_id),
            )).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Connection was not found")
            if existing["provider"] != body.provider:
                raise HTTPException(status_code=422, detail="Provider cannot be changed on a saved connection")
            row = await (await connection.execute(
                """UPDATE provider_connections SET display_name = %s,
                   encrypted_api_key = %s, key_suffix = %s, status = 'configured', updated_at = NOW()
                   WHERE id = %s AND company_id = %s
                   RETURNING id, provider, display_name, key_suffix, status, updated_at""",
                (body.display_name.strip(), _encrypt_for_storage(key), key[-4:],
                 connection_id, company_id),
            )).fetchone()
            await _audit(connection, request.state.request_id, owner, "update_provider_connection",
                         {"company_id": company_id, "connection_id": connection_id})
    return row


@router.post("/companies/{company_id}/connections/{connection_id}/test")
async def test_connection(
    request: Request, company_id: str, connection_id: int,
    body: ConnectionTest, owner: Owner,
) -> dict:
    _company_exists(company_id)
    model_name = _model_name(body.model_name)
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        row = await (await connection.execute(
            """SELECT id, provider, encrypted_api_key FROM provider_connections
               WHERE id = %s AND company_id = %s""", (connection_id, company_id),
        )).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Connection was not found")
    try:
        await _chat([{"role": "user", "content": "Reply OK."}], ModelSetting(
            row["id"], "simple", row["provider"], model_name, None, None,
            decrypt_key(row["encrypted_api_key"]),
        ))
        status = "tested"
        reason = None
    except Exception as error:
        status = "needs_attention"
        reason = _failure_reason(error) if _provider_failure(error) else "connection_test_failed"
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            await connection.execute(
                "UPDATE provider_connections SET status = %s, updated_at = NOW() "
                "WHERE id = %s AND company_id = %s", (status, connection_id, company_id),
            )
            await _audit(connection, request.state.request_id, owner, "test_provider_connection",
                         {"company_id": company_id, "connection_id": connection_id, "status": status})
    messages = {
        "provider_authentication": "Provider rejected the API key",
        "provider_model_configuration": "Provider rejected the model ID or request configuration",
        "rate_limit": "Provider rate limit reached",
        "timeout": "Provider connection timed out",
        "provider_unavailable": "Provider is unavailable",
        "network_failure": "Provider network connection failed",
        "provider_configuration": "Provider connection configuration is incomplete",
        "connection_test_failed": "Provider did not return a usable test response",
    }
    return {"status": status, "success": status == "tested", "reason": reason,
            "message": "Connection succeeded" if status == "tested" else messages[reason]}


@router.put("/companies/{company_id}/routing/{tier}")
async def set_company_assignment(
    request: Request, company_id: str,
    tier: Literal["simple", "medium", "complex", "fallback"],
    body: AssignmentInput, owner: Owner,
) -> dict:
    _company_exists(company_id)
    model_name = _model_name(body.model_name)
    if (tier == "fallback") != (body.fallback_max_complexity is not None):
        raise HTTPException(status_code=422, detail="Fallback capability is required only for fallback")
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            row = await (await connection.execute(
                "SELECT provider, status FROM provider_connections WHERE id = %s AND company_id = %s",
                (body.connection_id, company_id),
            )).fetchone()
            if row is None:
                raise HTTPException(status_code=422, detail="Choose a connection belonging to this company")
            if row["status"] == "needs_attention":
                raise HTTPException(status_code=422, detail="Test or update this provider connection first")
            updated = await (await connection.execute(
                """INSERT INTO company_model_assignments
                   (company_id, tier, connection_id, model_name, fallback_max_complexity)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (company_id, tier) DO UPDATE SET
                   connection_id = EXCLUDED.connection_id,
                   model_name = EXCLUDED.model_name,
                   fallback_max_complexity = EXCLUDED.fallback_max_complexity,
                   updated_at = NOW()
                   RETURNING company_id, tier, connection_id, model_name, fallback_max_complexity""",
                (company_id, tier, body.connection_id, model_name,
                 body.fallback_max_complexity),
            )).fetchone()
            await _audit(connection, request.state.request_id, owner, "set_company_assignment", updated)
    return updated


def _provider_configured(provider: str) -> bool:
    settings = get_settings()
    if provider == "groq":
        return bool(settings.groq_api_key and settings.groq_api_key.get_secret_value())
    if provider == "gemini":
        return bool(settings.gemini_api_key and settings.gemini_api_key.get_secret_value())
    if provider in {"qwen", "openai_compatible"}:
        return bool(settings.qwen3_base_url.strip())
    return False


@router.get("")
async def get_owner_settings(owner: Owner) -> dict:
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        models = await (await connection.execute(
            "SELECT * FROM model_settings ORDER BY level, active DESC, id DESC"
        )).fetchall()
        switches = await (await connection.execute(
            "SELECT * FROM company_settings ORDER BY company_id"
        )).fetchall()
    companies = get_credit_connector().list_companies()
    return {
        "models": models, "company_settings": switches, "companies": companies,
        "provider_configured": {
            provider: _provider_configured(provider)
            for provider in {model["provider"] for model in models}
        },
    }


@router.put("/models/{level}")
async def set_model(
    request: Request, level: Literal["light", "strong"], body: ModelUpdate,
    owner: Owner,
) -> dict:
    model_name = body.model_name.strip()
    if not model_name:
        raise HTTPException(status_code=422, detail="Model name is required")
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            await connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"model:{level}",))
            previous = await (await connection.execute(
                "SELECT provider, model_name FROM model_settings WHERE level = %s AND active",
                (level,),
            )).fetchone()
            await connection.execute(
                "UPDATE model_settings SET active = false, updated_at = NOW() WHERE level = %s AND active",
                (level,),
            )
            updated = await (await connection.execute(
                """INSERT INTO model_settings
                    (level, provider, model_name, input_price_per_1k, output_price_per_1k, active)
                    VALUES (%s, %s, %s, %s, %s, true) RETURNING *""",
                (level, body.provider, model_name, body.input_price_per_1k,
                 body.output_price_per_1k),
            )).fetchone()
            await _audit(connection, request.state.request_id, owner, "set_model", {
                "level": level, "previous": previous, "provider": body.provider,
                "model_name": model_name,
            })
    return updated


@router.put("/companies/{company_id}")
async def set_company_settings(
    request: Request, company_id: str, body: CompanyUpdate, owner: Owner,
) -> dict:
    if get_credit_connector().get_company(company_id) is None:
        raise HTTPException(status_code=404, detail="Company was not found")
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            updated = await (await connection.execute(
                """INSERT INTO company_settings
                    (company_id, strong_allowed, auto_fallback, strong_for_personal_data)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (company_id) DO UPDATE SET
                    strong_allowed = EXCLUDED.strong_allowed,
                    auto_fallback = EXCLUDED.auto_fallback,
                    strong_for_personal_data = EXCLUDED.strong_for_personal_data
                    RETURNING *""",
                (company_id, body.strong_allowed, body.auto_fallback,
                 body.strong_for_personal_data),
            )).fetchone()
            await _audit(connection, request.state.request_id, owner, "set_company_model_settings", updated)
    return updated


@router.put("/companies/{company_id}/light-model")
async def set_company_light_model(
    request: Request, company_id: str, body: LightModelSelection, owner: Owner,
) -> dict:
    if get_credit_connector().get_company(company_id) is None:
        raise HTTPException(status_code=404, detail="Company was not found")
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        async with connection.transaction():
            model = None
            if body.light_model_id is not None:
                model = await (await connection.execute(
                    "SELECT id, level, provider, model_name FROM model_settings WHERE id = %s",
                    (body.light_model_id,),
                )).fetchone()
                if model is None or model["level"] != "light":
                    raise HTTPException(status_code=422, detail="Choose a Light model")
                if not _provider_configured(model["provider"]):
                    raise HTTPException(
                        status_code=400,
                        detail=f"{model['provider']} is not configured on the server",
                    )
            previous = await (await connection.execute(
                "SELECT light_model_id FROM company_settings WHERE company_id = %s",
                (company_id,),
            )).fetchone()
            updated = await (await connection.execute(
                """INSERT INTO company_settings (company_id, light_model_id)
                   VALUES (%s, %s)
                   ON CONFLICT (company_id) DO UPDATE SET
                       light_model_id = EXCLUDED.light_model_id
                   RETURNING *""",
                (company_id, body.light_model_id),
            )).fetchone()
            await _audit(connection, request.state.request_id, owner,
                         "set_company_light_model", {
                             "company_id": company_id,
                             "previous_model_id": previous["light_model_id"] if previous else None,
                             "light_model_id": body.light_model_id,
                             "provider": model["provider"] if model else None,
                             "model_name": model["model_name"] if model else None,
                         })
    return updated


async def _audit(
    connection: psycopg.AsyncConnection, request_id: UUID, owner: Identity,
    action: str, details: dict,
) -> None:
    await connection.execute(
        """INSERT INTO audit_records
            (request_id, user_id, company_id, role, event_type, action, result, details)
            VALUES (%s, %s, %s, %s, 'model_settings', %s, 'success', %s)""",
        (request_id, owner.user_id, owner.company_id, owner.role.value,
         action, Jsonb(details)),
    )
