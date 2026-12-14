"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
import psycopg

from app.api import (
    chat_router,
    company_router,
    credit_router,
    export_router,
    owner_usage_router,
    owner_settings_router,
    usage_insights_router,
    policy_router,
    register_credit_error_handlers,
    register_policy_error_handlers,
)
from app.audit.middleware import audit_request
from app.auth import Action, Identity, require
from app.config import get_settings
from app.policies.embeddings import ensure_embedding_column_size
from app.routing.company import ensure_credentials_ready


logger = logging.getLogger(__name__)
@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Fail on vector size mismatch and report an empty active index."""

    await ensure_embedding_column_size()
    await ensure_credentials_ready()
    async with await psycopg.AsyncConnection.connect(get_settings().database_url) as connection:
        cursor = await connection.execute(
            """
            SELECT COUNT(*) FROM policy_chunks pc
            JOIN policies p ON p.id = pc.policy_id
            WHERE p.status = 'active'
            """
        )
        count = (await cursor.fetchone())[0]
    if count == 0:
        logger.error("The HR policy knowledge base has no active chunks")
    yield


app = FastAPI(title="HCM AI Assistant", lifespan=lifespan)
settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[str(settings.dashboard_origin).rstrip("/")],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
app.middleware("http")(audit_request)
app.include_router(company_router)
app.include_router(credit_router)
app.include_router(policy_router)
app.include_router(chat_router)
app.include_router(export_router)
app.include_router(owner_usage_router)
app.include_router(owner_settings_router)
app.include_router(usage_insights_router)
register_credit_error_handlers(app)
register_policy_error_handlers(app)


@app.get("/health")
async def health() -> dict[str, str]:
    """Report whether the API process is running."""

    return {"status": "ok"}


@app.get("/test/credit-manager")
async def credit_manager_test(
    user: Annotated[Identity, Depends(require(Action.ASSIGN_CREDITS))],
) -> dict[str, str | bool]:
    """Proof route restricted to credit managers."""

    return {"allowed": True, "user_id": user.user_id}


@app.get("/test/product-owner")
async def product_owner_test(
    user: Annotated[Identity, Depends(require(Action.REGISTER_COMPANY))],
) -> dict[str, str | bool]:
    """Proof route restricted to product owners."""

    return {"allowed": True, "user_id": user.user_id}
