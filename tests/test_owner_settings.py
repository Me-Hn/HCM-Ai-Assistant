"""Only the owner can change routing settings, and changes are audited."""

import asyncio

import httpx
import psycopg
from fastapi import Request
from pydantic import SecretStr

from app.auth import Identity, Role, get_current_user
from app.config import get_settings
from app.connectors import get_credit_connector
from app.main import app
from app.routing.llm_client import load_routing_settings


def put(path, body, role):
    async def run():
        async def current_user(req: Request):
            user = Identity(user_id="settings-test", company_id="platform", role=role)
            req.state.identity = user
            return user

        app.dependency_overrides[get_current_user] = current_user
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://app.test",
            ) as client:
                return await client.put(path, json=body)
        finally:
            app.dependency_overrides.clear()

    return asyncio.run(run())


def test_model_and_company_changes_are_owner_only_and_audited():
    model = {"provider": "qwen", "model_name": "test-qwen-model",
             "input_price_per_1k": "0.1", "output_price_per_1k": "0.2"}
    path = "/owner/settings/models/light"
    assert put(path, model, Role.EMPLOYEE).status_code == 403
    saved = put(path, model, Role.PRODUCT_OWNER)
    assert saved.status_code == 200
    assert saved.json()["model_name"] == "test-qwen-model"
    company_id = get_credit_connector().list_companies()[0]["id"]
    switches = {"strong_allowed": True, "auto_fallback": True,
                "strong_for_personal_data": False}
    assert put(f"/owner/settings/companies/{company_id}", switches, Role.CREDIT_MANAGER).status_code == 403
    changed = put(f"/owner/settings/companies/{company_id}", switches, Role.PRODUCT_OWNER)
    assert changed.status_code == 200
    assert changed.json()["strong_allowed"] is True
    with psycopg.connect(get_settings().database_url) as connection:
        audit = connection.execute(
            "SELECT action FROM audit_records WHERE user_id = 'settings-test' "
            "AND event_type = 'model_settings' ORDER BY id DESC LIMIT 2"
        ).fetchall()
    assert {row[0] for row in audit} == {"set_model", "set_company_model_settings"}


def test_owner_can_choose_different_light_models_per_company(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "groq_api_key", SecretStr("test-groq-key"))
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-gemini-key"))
    with psycopg.connect(settings.database_url) as connection:
        models = connection.execute(
            """SELECT id, provider FROM model_settings
               WHERE level = 'light' AND provider IN ('groq', 'gemini')
               ORDER BY id DESC"""
        ).fetchall()
        selected = {provider: model_id for model_id, provider in models}
        previous = dict(connection.execute(
            "SELECT company_id, light_model_id FROM company_settings "
            "WHERE company_id IN ('company-a', 'company-b')"
        ).fetchall())
        global_light = connection.execute(
            "SELECT id FROM model_settings WHERE level = 'light' AND active"
        ).fetchone()
    assert {"groq", "gemini"} <= selected.keys()
    try:
        path_a = "/owner/settings/companies/company-a/light-model"
        path_b = "/owner/settings/companies/company-b/light-model"
        assert put(path_a, {"light_model_id": selected["groq"]}, Role.EMPLOYEE).status_code == 403
        assert put(path_b, {"light_model_id": -1}, Role.PRODUCT_OWNER).status_code == 422
        assert put(path_b, {"light_model_id": 999999999999}, Role.PRODUCT_OWNER).status_code == 422
        monkeypatch.setattr(settings, "gemini_api_key", None)
        assert put(path_b, {"light_model_id": selected["gemini"]}, Role.PRODUCT_OWNER).status_code == 400
        monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-gemini-key"))
        assert put(path_a, {"light_model_id": selected["groq"]}, Role.PRODUCT_OWNER).status_code == 200
        assert put(path_b, {"light_model_id": selected["gemini"]}, Role.PRODUCT_OWNER).status_code == 200
        a_models, _ = asyncio.run(load_routing_settings("company-a"))
        b_models, _ = asyncio.run(load_routing_settings("company-b"))
        assert a_models["light"].provider == "groq"
        assert b_models["light"].provider == "gemini"
        assert a_models["light"].id != b_models["light"].id
        with psycopg.connect(settings.database_url) as connection:
            assert connection.execute(
                "SELECT id FROM model_settings WHERE level = 'light' AND active"
            ).fetchone() == global_light
            rows = connection.execute(
                """SELECT action, details->>'company_id' FROM audit_records
                   WHERE user_id = 'settings-test' AND action = 'set_company_light_model'
                   ORDER BY id DESC LIMIT 2"""
            ).fetchall()
        assert {company for _, company in rows} == {"company-a", "company-b"}
    finally:
        with psycopg.connect(settings.database_url) as connection:
            for company_id in ("company-a", "company-b"):
                connection.execute(
                    "UPDATE company_settings SET light_model_id = %s WHERE company_id = %s",
                    (previous.get(company_id), company_id),
                )
