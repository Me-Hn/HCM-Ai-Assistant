"""Integration tests for policy HTTP routes."""

import asyncio
from io import BytesIO
from typing import Any

from docx import Document
import httpx
import psycopg
import pytest
from fastapi import Request
from psycopg.rows import dict_row

import app.policies.service as policy_service
from app.auth import Identity, Role, get_current_user
from app.config import get_settings
from app.main import app
from app.policies import PolicyUpload, activate_policy, upload_policy


USERS = {
    Role.EMPLOYEE: Identity(
        user_id="employee-a1",
        company_id="company-a",
        role=Role.EMPLOYEE,
    ),
    Role.CREDIT_MANAGER: Identity(
        user_id="manager-a",
        company_id="company-a",
        role=Role.CREDIT_MANAGER,
    ),
    Role.PRODUCT_OWNER: Identity(
        user_id="product-owner",
        company_id="platform",
        role=Role.PRODUCT_OWNER,
    ),
    Role.MANAGER: Identity(user_id="manager-leave-a", company_id="company-a", role=Role.MANAGER),
    Role.HR: Identity(user_id="hr-a", company_id="company-a", role=Role.HR),
}
MANAGER_B = Identity(
    user_id="manager-b",
    company_id="company-b",
    role=Role.CREDIT_MANAGER,
)
WORD_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


@pytest.fixture(autouse=True)
def policy_api_store(monkeypatch: pytest.MonkeyPatch) -> None:
    with psycopg.connect(get_settings().database_url, autocommit=True) as connection:
        connection.execute(
            """
            TRUNCATE policy_chunks, policies, policy_files
            RESTART IDENTITY CASCADE
            """
        )

    async def fake_embed_texts(texts, **_):
        vector = [1.0] + [0.0] * (
            get_settings().gemini_embedding_dimensions - 1
        )
        return [vector.copy() for _ in texts]

    monkeypatch.setattr(policy_service, "embed_texts", fake_embed_texts)


def word_bytes(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def request_api(
    user: Identity,
    method: str,
    path: str,
    *,
    data: dict[str, str] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
) -> httpx.Response:
    async def request() -> httpx.Response:
        async def override_current_user(request: Request) -> Identity:
            request.state.identity = user
            return user

        app.dependency_overrides[get_current_user] = override_current_user
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://app",
            ) as client:
                return await client.request(
                    method,
                    path,
                    data=data,
                    files=files,
                )
        finally:
            app.dependency_overrides.clear()

    return asyncio.run(request())


def create_policy(
    manager: Identity,
    name: str = "Leave policy",
    *,
    active: bool = False,
) -> dict[str, Any]:
    async def create() -> dict[str, Any]:
        def fake_embedder(texts: list[str]) -> list[list[float]]:
            vector = [1.0] + [0.0] * (
                get_settings().gemini_embedding_dimensions - 1
            )
            return [vector.copy() for _ in texts]

        policy = await upload_policy(
            manager,
            manager.company_id,
            name,
            PolicyUpload(
                file_name="policy.docx",
                content_type=WORD_TYPE,
                content=word_bytes("leave vacation source text"),
            ),
            embedder=fake_embedder,
        )
        if active:
            return await activate_policy(manager, policy["id"])
        return policy

    return asyncio.run(create())


def own_policy_for(user: Identity) -> dict[str, Any]:
    manager = (
        USERS[Role.PRODUCT_OWNER]
        if user.role is Role.PRODUCT_OWNER
        else USERS[Role.CREDIT_MANAGER]
    )
    return create_policy(manager)


@pytest.mark.parametrize("role", list(Role))
def test_upload_route_with_each_role(role: Role) -> None:
    response = request_api(
        USERS[role],
        "POST",
        "/policies/upload",
        data={"name": "Uploaded policy", "company_id": "company-b"},
        files={"file": ("policy.docx", word_bytes("leave rules"), WORD_TYPE)},
    )

    expected = 200 if role in {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER} else 403
    assert response.status_code == expected, response.text
    if response.status_code == 200:
        assert response.json()["company_id"] == USERS[role].company_id


@pytest.mark.parametrize("role", list(Role))
def test_activate_route_with_each_role(role: Role) -> None:
    policy = own_policy_for(USERS[role])

    response = request_api(
        USERS[role],
        "POST",
        f"/policies/{policy['id']}/activate",
    )

    expected = 200 if role in {Role.CREDIT_MANAGER, Role.PRODUCT_OWNER} else 403
    assert response.status_code == expected, response.text
    if response.status_code == 200:
        assert response.json()["status"] == "active"


@pytest.mark.parametrize("role", list(Role))
def test_list_route_with_each_role(role: Role) -> None:
    policy = own_policy_for(USERS[role])
    create_policy(MANAGER_B, name="Company B only")

    response = request_api(USERS[role], "GET", "/policies")

    if role in {Role.EMPLOYEE, Role.MANAGER, Role.HR}:
        assert response.status_code == 403
        assert policy["name"] not in response.text
        return
    assert response.status_code == 200
    assert response.json()
    assert all(
        policy["name"] != "Company B only" for policy in response.json()
    )
    assert {"name", "version", "status"} <= response.json()[0].keys()


@pytest.mark.parametrize("role", list(Role))
def test_download_route_with_each_role(role: Role) -> None:
    policy = own_policy_for(USERS[role])

    response = request_api(
        USERS[role],
        "GET",
        f"/policies/{policy['id']}/file",
    )

    if role in {Role.EMPLOYEE, Role.MANAGER, Role.HR}:
        assert response.status_code == 403
        assert policy["name"] not in response.text
        return
    assert response.status_code == 200
    assert response.content
    assert response.headers["content-type"].startswith(WORD_TYPE)


def test_company_a_gets_404_for_company_b_policy() -> None:
    policy_b = create_policy(MANAGER_B)

    download = request_api(
        USERS[Role.CREDIT_MANAGER],
        "GET",
        f"/policies/{policy_b['id']}/file",
    )
    activate = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        f"/policies/{policy_b['id']}/activate",
    )

    assert download.status_code == 404
    assert activate.status_code == 404
    assert download.json() == {"detail": "Policy was not found"}
    assert activate.json() == {"detail": "Policy was not found"}


def test_upload_rejects_large_wrong_and_bad_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = USERS[Role.CREDIT_MANAGER]
    monkeypatch.setattr(get_settings(), "policy_max_file_bytes", 10)
    too_large = request_api(
        user,
        "POST",
        "/policies/upload",
        data={"name": "Large"},
        files={"file": ("large.docx", word_bytes("leave"), WORD_TYPE)},
    )
    monkeypatch.setattr(get_settings(), "policy_max_file_bytes", 10_000_000)
    wrong_type = request_api(
        user,
        "POST",
        "/policies/upload",
        data={"name": "Wrong"},
        files={"file": ("policy.txt", b"leave", "text/plain")},
    )
    blank_name = request_api(
        user,
        "POST",
        "/policies/upload",
        data={"name": "   "},
        files={"file": ("policy.docx", word_bytes("leave"), WORD_TYPE)},
    )
    bad_id = request_api(user, "POST", "/policies/not-a-uuid/activate")

    assert too_large.status_code == 413
    assert wrong_type.status_code == 415
    assert blank_name.status_code == 422
    assert bad_id.status_code == 422


def test_file_text_is_not_written_to_route_audit() -> None:
    secret = "private-route-policy-text"
    response = request_api(
        USERS[Role.CREDIT_MANAGER],
        "POST",
        "/policies/upload",
        data={"name": "Audited"},
        files={"file": ("policy.docx", word_bytes(secret), WORD_TYPE)},
    )

    assert response.status_code == 200
    with psycopg.connect(
        get_settings().database_url,
        row_factory=dict_row,
    ) as connection:
        records = connection.execute(
            "SELECT details FROM audit_records WHERE request_id = %s",
            (response.headers["X-Request-ID"],),
        ).fetchall()

    assert records
    assert secret not in str(records)
