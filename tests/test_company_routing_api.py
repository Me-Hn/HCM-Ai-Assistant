"""Owner configuration keeps credentials encrypted and company scoped."""

import asyncio
from pathlib import Path
import shutil
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import Request
import httpx
import psycopg
from pydantic import SecretStr

from app.auth import Identity, Role, get_current_user
from app.config import get_settings
from app.connectors.mock import MockCreditConnector
from app.main import app
from app.routing.company import load_company_assignments
from app.routing import llm_client
import app.api.owner_settings as owner_api
import pytest


@pytest.fixture(autouse=True)
def isolated_companies(tmp_path: Path, monkeypatch):
    shutil.copy(Path(__file__).resolve().parents[1] / "mock_data" / "companies.json",
                tmp_path / "companies.json")
    monkeypatch.setattr(owner_api, "get_credit_connector", lambda: MockCreditConnector(tmp_path))
    # Interrupted runs may leave these test-only connections in the reused test DB.
    with psycopg.connect(get_settings().database_url) as connection:
        ids = [row[0] for row in connection.execute(
            "SELECT id FROM provider_connections WHERE display_name IN "
            "('Company A Groq', 'Company B Gemini', 'Test connection')"
        )]
        if ids:
            connection.execute("DELETE FROM company_model_assignments WHERE connection_id = ANY(%s)", (ids,))
            connection.execute("DELETE FROM provider_connections WHERE id = ANY(%s)", (ids,))


def request(method: str, path: str, role: Role, body=None):
    async def run():
        async def current_user(req: Request):
            user = Identity(user_id="dynamic-test", company_id="platform", role=role)
            req.state.identity = user
            return user
        app.dependency_overrides[get_current_user] = current_user
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://app.test",
            ) as client:
                return await client.request(method, path, json=body)
        finally:
            app.dependency_overrides.clear()
    return asyncio.run(run())


def test_connection_reuse_encryption_isolation_and_authorization(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "provider_credentials_key", SecretStr(Fernet.generate_key().decode()))
    base_a = "/owner/settings/companies/company-a"
    base_b = "/owner/settings/companies/company-b"
    body = {"provider": "groq", "display_name": "Company A Groq", "api_key": "mock-secret-12345"}
    connection_id = None
    connection_id_b = None
    with psycopg.connect(settings.database_url) as connection:
        try:
            assert request("POST", f"{base_a}/connections", Role.EMPLOYEE, body).status_code == 403
            assert request("GET", f"{base_a}/routing", Role.EMPLOYEE).status_code == 403
            saved = request("POST", f"{base_a}/connections", Role.PRODUCT_OWNER, body)
            assert saved.status_code == 201
            assert body["api_key"] not in saved.text
            connection_id = saved.json()["id"]
            row = connection.execute(
                "SELECT encrypted_api_key FROM provider_connections WHERE id = %s", (connection_id,),
            ).fetchone()
            assert body["api_key"].encode() not in row[0]
            assert request("GET", f"{base_a}/routing", Role.PRODUCT_OWNER).status_code == 200
            assert body["api_key"] not in request("GET", f"{base_a}/routing", Role.PRODUCT_OWNER).text
            assignment = {"connection_id": connection_id, "model_name": "mock-model"}
            for tier in ("simple", "medium"):
                response = request("PUT", f"{base_a}/routing/{tier}", Role.PRODUCT_OWNER, assignment)
                assert response.status_code == 200, response.text
            assert request("PUT", f"{base_b}/routing/simple", Role.PRODUCT_OWNER, assignment).status_code == 422
            saved_b = request("POST", f"{base_b}/connections", Role.PRODUCT_OWNER,
                              {"provider": "gemini", "display_name": "Company B Gemini",
                               "api_key": "mock-b-secret-12345"})
            assert saved_b.status_code == 201
            connection_id_b = saved_b.json()["id"]
            assert request("PUT", f"{base_b}/routing/simple", Role.PRODUCT_OWNER,
                           {"connection_id": connection_id_b, "model_name": "b-model"}).status_code == 200
            assert request("POST", f"{base_b}/connections/{connection_id}/test", Role.PRODUCT_OWNER,
                           {"model_name": "mock-model"}).status_code == 404
            assert request("PUT", f"{base_a}/routing/complex", Role.EMPLOYEE, assignment).status_code == 403
            routes_a = asyncio.run(load_company_assignments("company-a"))
            routes_b = asyncio.run(load_company_assignments("company-b"))
            assert routes_a[0]["simple"].api_key == body["api_key"]
            assert routes_a[0]["medium"].api_key == body["api_key"]
            assert routes_b[0]["simple"].provider == "gemini"
            assert routes_b[0]["simple"].model_name == "b-model"
            assert routes_b[0]["simple"].api_key == "mock-b-secret-12345"
            assert routes_b[0]["simple"].api_key != routes_a[0]["simple"].api_key
            async def fake_chat(_messages, setting):
                return llm_client.ModelReply("answer", "actual-provider-model", 4, 2, 6)
            monkeypatch.setattr(llm_client, "_chat", fake_chat)
            request_id = uuid4()
            asyncio.run(llm_client.call_with_routing(
                request_id, "company-a", "user-a", "policy_question",
                [{"role": "user", "content": "What is sick leave?"}], True,
                company_assignments=routes_a,
            ))
            with psycopg.connect(settings.database_url) as usage_connection:
                used = usage_connection.execute(
                    "SELECT complexity, classification_reason, selected_tier, provider, model_name, "
                    "success FROM usage_records WHERE request_id = %s", (request_id,),
                ).fetchone()
            assert used == ("simple", "direct_request", "simple", "groq", "actual-provider-model", True)
        finally:
            if connection_id is not None:
                connection.execute("DELETE FROM company_model_assignments WHERE connection_id = %s", (connection_id,))
                connection.execute("DELETE FROM provider_connections WHERE id = %s", (connection_id,))
            if connection_id_b is not None:
                connection.execute("DELETE FROM company_model_assignments WHERE connection_id = %s", (connection_id_b,))
                connection.execute("DELETE FROM provider_connections WHERE id = %s", (connection_id_b,))
            connection.commit()


def test_connection_test_reports_result_without_secret(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "provider_credentials_key", SecretStr(Fernet.generate_key().decode()))
    base = "/owner/settings/companies/company-a"
    saved = request("POST", f"{base}/connections", Role.PRODUCT_OWNER,
                    {"provider": "gemini", "display_name": "Test connection",
                     "api_key": "mock-test-secret"})
    assert saved.status_code == 201
    connection_id = saved.json()["id"]
    assert request("PUT", f"{base}/connections/{connection_id}", Role.EMPLOYEE,
                   {"provider": "gemini", "display_name": "Test connection",
                    "api_key": "mock-test-secret"}).status_code == 403
    assert request("POST", f"{base}/connections/{connection_id}/test", Role.EMPLOYEE,
                   {"model_name": "mock-model"}).status_code == 403
    async def fake_chat(_messages, setting):
        assert setting.api_key == "mock-test-secret"
        return object()
    monkeypatch.setattr(owner_api, "_chat", fake_chat)
    try:
        result = request("POST", f"{base}/connections/{connection_id}/test",
                         Role.PRODUCT_OWNER, {"model_name": "mock-model"})
        assert result.status_code == 200
        assert result.json()["success"] is True
        assert "mock-test-secret" not in result.text
        async def failing_chat(_messages, _setting):
            raise RuntimeError("mock-test-secret should not be disclosed")
        monkeypatch.setattr(owner_api, "_chat", failing_chat)
        result = request("POST", f"{base}/connections/{connection_id}/test",
                         Role.PRODUCT_OWNER, {"model_name": "mock-model"})
        assert result.status_code == 200
        assert result.json()["success"] is False
        assert "mock-test-secret" not in result.text
    finally:
        with psycopg.connect(settings.database_url) as connection:
            connection.execute("DELETE FROM provider_connections WHERE id = %s", (connection_id,))


def test_missing_master_key_is_a_controlled_configuration_error(monkeypatch):
    monkeypatch.setattr(get_settings(), "provider_credentials_key", None)
    response = request("POST", "/owner/settings/companies/company-a/connections",
                       Role.PRODUCT_OWNER,
                       {"provider": "groq", "display_name": "No key",
                        "api_key": "mock-secret-12345"})
    assert response.status_code == 503
    assert "mock-secret-12345" not in response.text
