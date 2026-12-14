"""Dashboard login, role navigation, and safe-error tests."""

import asyncio
from collections.abc import Awaitable, Callable
import json
import re

import httpx
from dashboard.config import DashboardSettings
from dashboard.main import create_app


IDENTITIES = {
    "secret-employee-token": {
        "user_id": "employee-a1",
        "company_id": "company-a",
        "role": "employee",
    },
    "secret-manager-token": {
        "user_id": "manager-a",
        "company_id": "company-a",
        "role": "credit_manager",
    },
    "secret-owner-token": {
        "user_id": "product-owner",
        "company_id": "platform",
        "role": "product_owner",
    },
}


def _agent_handler(request: httpx.Request) -> httpx.Response:
    authorization = request.headers.get("authorization", "")
    token = authorization.removeprefix("Bearer ")
    identity = IDENTITIES.get(token)
    if token == "credit-manager":
        identity = IDENTITIES["secret-manager-token"]
    if token in {"credit-manager:company-a", "credit-manager:company-b"}:
        company_id = token.removeprefix("credit-manager:")
        identity = {
            "user_id": f"manager-{company_id[-1]}",
            "company_id": company_id,
            "role": "credit_manager",
        }
    if token == "employee:registered-1":
        identity = {"user_id": "registered-1", "company_id": "company-b", "role": "employee"}
    if token == "employee:employee-a1":
        identity = IDENTITIES["secret-employee-token"]
    if identity is None:
        return httpx.Response(401, json={"detail": "raw authentication failure"})

    path = request.url.path
    role = identity["role"]
    if path.startswith("/owner/usage"):
        if role != "product_owner":
            return httpx.Response(403)
        if path == "/owner/usage/credits/company-a":
            return httpx.Response(200, json={"company_id": "company-a", "company_name": "Acme",
                "credits_used": 7, "operations": 1, "employees": [{"employee_id": "employee-a1",
                "employee_name": "Alice", "credits_used": 7, "operations": 1,
                "model_usage": [{"provider": "groq", "model_name": "model-a", "calls": 1,
                "input_tokens": 12, "output_tokens": 3}]}]})
        if path == "/owner/usage/credits":
            return httpx.Response(200, json=[{"company_id": "company-a", "company_name": "Acme",
                "credits_used": 7, "operations": 1, "employee_count": 1}])
        if path.endswith("/summary"):
            return httpx.Response(200, json={"totals": {
                "calls": 1, "total_tokens": 12, "cost_estimate": "0.01",
                "light_calls": 1, "strong_calls": 0,
            }, "by_model_company_day": []})
        if path.endswith("/alerts"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"items": [{
            "created_at": "2026-12-12T00:00:00Z", "company_id": "company-a",
            "task_type": "policy_question", "level": "light", "provider": "qwen",
            "model_name": "provider-version", "total_tokens": 12,
            "cost_estimate": "0.01", "success": True, "fallback_used": False,
        }], "total": 1, "page": 1, "page_size": 50})
    if path == "/owner/settings":
        if role != "product_owner":
            return httpx.Response(403)
        return httpx.Response(200, json={"models": [], "company_settings": [],
                                         "companies": [{"id": "company-a", "name": "Company A"}]})
    if path.startswith("/owner/settings/"):
        return httpx.Response(200 if role == "product_owner" else 403, json={})
    if path == "/me":
        return httpx.Response(200, json=identity)
    if path == "/dev/companies":
        if role != "credit_manager":
            return httpx.Response(403)
        return httpx.Response(200, json=[
            {"id": "company-a", "name": "Company A"},
            {"id": "company-b", "name": "Company B"},
        ])
    if path == "/dev/employees":
        if role != "credit_manager":
            return httpx.Response(403)
        return httpx.Response(200, json=[
            {"id": "employee-a1", "name": "Employee A One", "company_id": "company-a"},
            {"id": "registered-1", "name": "Registered Employee", "company_id": "company-b"},
        ])
    if path == "/admin/companies" and request.method == "GET":
        if role != "product_owner":
            return httpx.Response(403, json={"detail": "/private/internal/path"})
        return httpx.Response(
            200,
            json=[
                {
                    "id": "company-a",
                    "name": "Company A <script>alert(1)</script>",
                    "credit_pool": 40,
                }
            ],
        )
    if path == "/admin/companies" and request.method == "POST":
        if role != "product_owner":
            return httpx.Response(403, json={"detail": "raw permission details"})
        return httpx.Response(
            200,
            json={"id": "company-new", "name": "New Company", "credit_pool": 0},
        )
    if path.startswith("/admin/companies/") and path.endswith("/credits"):
        if role != "product_owner":
            return httpx.Response(403, json={"detail": "raw permission details"})
        return httpx.Response(200, json={"type": "given"})
    if path == "/credits/pool":
        return httpx.Response(
            200,
            json=[{"id": identity["company_id"], "name": "Selected company", "credit_pool": 100}],
        )
    if path == "/company/employees":
        if role not in {"credit_manager", "product_owner"}:
            return httpx.Response(403, json={"detail": "raw permission details"})
        if request.method == "POST":
            if role != "credit_manager":
                return httpx.Response(403, json={"detail": "raw permission details"})
            return httpx.Response(200, json={
                "id": "employee-new", "name": "New Colleague",
                "role": "employee", "credit_balance": 0,
            })
        return httpx.Response(
            200,
            json=[
                {
                    "id": "employee-a1",
                    "name": "Employee A One",
                    "role": "employee",
                    "credit_balance": 10,
                }
            ],
        )
    if path == "/credits/me":
        return httpx.Response(
            200,
            json={
                "user_id": identity["user_id"],
                "company_id": identity["company_id"],
                "balance": 10,
            },
        )
    if path == "/credits/ledger":
        return httpx.Response(
            200,
            json=[
                {
                    "id": "move-1",
                    "time": "2026-11-30T10:00:00Z",
                    "type": "assigned",
                    "company_id": identity["company_id"],
                    "user_id": identity["user_id"],
                    "amount": 5,
                    "balance_after": 10,
                    "request_id": "request-1",
                }
            ],
        )
    if path == "/credits/prices":
        return httpx.Response(200, json={"Standard": 2})
    if path == "/credits/assign":
        if role != "credit_manager":
            return httpx.Response(403, json={"detail": "raw permission details"})
        return httpx.Response(200, json={"type": "assigned"})
    if path == "/policies" and request.method == "GET":
        return httpx.Response(
            200,
            json=[
                {
                    "id": "11111111-1111-1111-1111-111111111111",
                    "name": "Annual leave",
                    "version": 1,
                    "status": "active",
                    "uploaded_by": "manager-a",
                    "created_at": "2026-11-30T10:00:00Z",
                }
            ],
        )
    if path == "/chat/ask" and request.method == "POST":
        question = request.content.decode()
        if "no-match" in question:
            return httpx.Response(200, json={"answer": "I don't know. Please ask your policy owner.", "sources": []})
        if "no-credits" in question:
            return httpx.Response(409, json={"detail": "internal balance data"})
        return httpx.Response(200, json={
            "answer": "Employees receive 20 days <script>alert(1)</script>.",
            "sources": [{"policy_name": "Leave <script>alert(1)</script>", "version": 2, "page_number": 3}],
        })
    return httpx.Response(404, json={"detail": "raw internal route detail"})


def _app():
    settings = DashboardSettings(
        agent_api_url="http://agent.test",
        dashboard_session_secret="test-secret-with-more-than-24-characters",
        dashboard_cookie_secure=False,
    )
    return create_app(settings, agent_transport=httpx.MockTransport(_agent_handler))


def _run(flow: Callable[[httpx.AsyncClient], Awaitable[None]]) -> None:
    async def run() -> None:
        transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://dashboard.test",
        ) as client:
            await flow(client)

    asyncio.run(run())


def _csrf(response: httpx.Response) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match is not None
    return match.group(1)


async def _login(client: httpx.AsyncClient, token: str) -> httpx.Response:
    login_page = await client.get("/login")
    return await client.post(
        "/login",
        data={"token": token, "csrf_token": _csrf(login_page)},
        follow_redirects=False,
    )


def test_login_uses_http_only_cookie_and_bad_token_is_refused() -> None:
    async def valid_login(client: httpx.AsyncClient) -> None:
        response = await _login(client, "secret-employee-token")
        assert response.status_code == 303
        assert "httponly" in response.headers["set-cookie"].lower()
        assert "secret-employee-token" not in response.text
    _run(valid_login)

    async def invalid_login(client: httpx.AsyncClient) -> None:
        login_page = await client.get("/login")
        response = await client.post(
            "/login",
            data={"token": "bad-token", "csrf_token": _csrf(login_page)},
        )
        assert response.status_code == 401
        assert "development token was refused" in response.text.lower()
        assert "bad-token" not in response.text
        assert "raw authentication failure" not in response.text
    _run(invalid_login)


def test_login_reports_identity_service_outage() -> None:
    settings = DashboardSettings(
        agent_api_url="http://agent.test",
        dashboard_session_secret="test-secret-with-more-than-24-characters",
        dashboard_cookie_secure=False,
    )
    app = create_app(
        settings,
        agent_transport=httpx.MockTransport(
            lambda request: httpx.Response(503, json={"detail": "internal audit failure"})
        ),
    )

    async def flow() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://dashboard.test",
        ) as client:
            response = await _login(client, "secret-employee-token")
            assert response.status_code == 503
            assert "service could not complete" in response.text.lower()
            assert "token was refused" not in response.text.lower()
            assert "internal audit failure" not in response.text

    asyncio.run(flow())


def test_employee_sees_only_employee_navigation_and_pages() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        home = await client.get("/")
        assert home.status_code == 200
        assert "My credits" in home.text
        assert "Insights at a glance" in home.text
        assert "Standard searches" in home.text
        assert "credits each" in home.text
        assert 'href="/companies"' not in home.text
        assert "Chat" in home.text and "Admin settings" in home.text
        assert (await client.get("/credits")).status_code == 200
        assert 'href="/policies"' not in home.text
        assert (await client.get("/policies")).status_code == 403
        assert (await client.get("/policies/11111111-1111-1111-1111-111111111111/download")).status_code == 403
        assert "ledger" not in (await client.get("/credits")).text.lower()
        assert (await client.get("/companies")).status_code == 403
    _run(flow)


def test_model_usage_page_is_owner_only() -> None:
    async def employee(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        assert (await client.get("/owner/usage")).status_code == 403
        assert (await client.get("/owner/usage/credits/company-a")).status_code == 403
    _run(employee)

    async def owner(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-owner-token")
        page = await client.get("/owner/usage")
        assert page.status_code == 200
        assert "provider-version" in page.text
        assert "Credit and model usage" in page.text
        assert "0.01" in page.text
        assert "Acme" in page.text
        assert 'href="/owner/usage/credits/company-a"' in page.text
        detail = await client.get("/owner/usage/credits/company-a")
        assert detail.status_code == 200
        assert "Alice" in detail.text and "model-a" in detail.text
    _run(owner)


def test_credit_history_page_is_owner_only() -> None:
    async def employee(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        response = await client.get("/owner/credits")
        assert response.status_code == 403
        assert "move-1" not in response.text
    _run(employee)

    async def manager(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-manager-token")
        assert (await client.get("/owner/credits")).status_code == 403
    _run(manager)

    async def owner(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-owner-token")
        response = await client.get("/owner/credits")
        assert response.status_code == 200
        assert "product-owner" in response.text
        assert "assigned" in response.text
    _run(owner)


def test_model_settings_page_is_owner_only() -> None:
    async def employee(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        assert (await client.get("/owner/settings")).status_code == 403
    _run(employee)

    async def owner(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-owner-token")
        page = await client.get("/owner/settings")
        assert page.status_code == 200
        assert "Light model" in page.text
        assert "Policy answer model" in page.text
        assert "Strong allowed" in page.text
    _run(owner)


def test_credit_manager_sees_company_credit_and_policy_management_pages() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-manager-token")
        home = await client.get("/")
        assert "Admin company" in home.text
        assert "Available credit distribution" in home.text
        assert "Employee A One" in home.text
        assert "Company credits" in home.text
        assert 'href="/companies"' not in home.text
        credits = await client.get("/credits")
        assert credits.status_code == 200
        assert "Assign credits" in credits.text
        assert "Register employee" in credits.text
        assert "Employee A One" in credits.text
        assert "Company ledger" not in credits.text
        assert "Upload a draft" in (await client.get("/policies")).text
        assert (await client.get("/companies")).status_code == 403
    _run(flow)


def test_credit_manager_registers_employee_before_assigning_credits() -> None:
    created: list[dict[str, str]] = []
    assigned: list[dict[str, str | int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/company/employees":
            if request.method == "POST":
                assert request.headers["authorization"] == "Bearer secret-manager-token"
                body = json.loads(request.content)
                created.append(body)
                return httpx.Response(200, json={
                    "id": "employee-new", "name": body["name"],
                    "role": "employee", "credit_balance": 0,
                })
            return httpx.Response(200, json=[{
                "id": "employee-new", "name": "New Colleague",
                "role": "employee", "credit_balance": 0,
            }] if created else [])
        if request.url.path == "/credits/assign":
            assigned.append(json.loads(request.content))
            return httpx.Response(200, json={"type": "assigned"})
        return _agent_handler(request)

    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-manager-token")
        page = await client.get("/credits")
        assert "Register an employee first" in page.text
        response = await client.post(
            "/employees/register",
            data={"name": "  New Colleague  ", "csrf_token": _csrf(page)},
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert "Employee registered" in response.text
        assert '<option value="employee-new">' in response.text
        assert created == [{"name": "New Colleague"}]

        assigned_response = await client.post(
            "/credits/assign",
            data={"employee_id": "employee-new", "amount": "4", "csrf_token": _csrf(response)},
            follow_redirects=True,
        )
        assert assigned_response.status_code == 200
        assert assigned == [{"employee_id": "employee-new", "amount": 4}]

    settings = DashboardSettings(
        agent_api_url="http://agent.test",
        dashboard_session_secret="test-secret-with-more-than-24-characters",
        dashboard_cookie_secure=False,
    )

    async def run() -> None:
        app = create_app(settings, agent_transport=httpx.MockTransport(handler))
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://dashboard.test"
        ) as client:
            await flow(client)

    asyncio.run(run())


def test_credit_manager_can_choose_registered_company_at_login() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        login_page = await client.get("/login")
        assert '<option value="company-b">Company B</option>' in login_page.text
        response = await client.post(
            "/login",
            data={"token": "credit-manager", "company_id": "company-b", "csrf_token": _csrf(login_page)},
            follow_redirects=False,
        )
        assert response.status_code == 303
        home = await client.get("/")
        assert "Company: company-b" in home.text
        assert 'href="/login">Switch company' in home.text
        credits = await client.get("/credits")
        assert credits.status_code == 200
        assert "Company: company-b" in credits.text

        switch_page = await client.get("/login")
        switched = await client.post(
            "/login",
            data={"token": "credit-manager", "company_id": "company-a", "csrf_token": _csrf(switch_page)},
            follow_redirects=False,
        )
        assert switched.status_code == 303
        assert "Company: company-a" in (await client.get("/")).text
    _run(flow)


def test_registered_employee_can_sign_in_to_own_company_dashboard() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        page = await client.get("/login")
        assert 'name="employee_id"' in page.text
        assert '<optgroup label="Company B">' in page.text
        assert '<option value="registered-1">Registered Employee</option>' in page.text

        signed_in = await client.post(
            "/login",
            data={
                "token": "employee", "company_id": "company-b",
                "employee_id": "registered-1", "csrf_token": _csrf(page),
            },
            follow_redirects=False,
        )
        assert signed_in.status_code == 303
        overview = await client.get("/")
        assert "Company: company-b" in overview.text
        assert "My credits" in overview.text
        assert "Company credits" not in overview.text
        assert (await client.get("/credits")).status_code == 200

    _run(flow)


def test_employee_login_rejects_missing_or_mismatched_employee_selection() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        page = await client.get("/login")
        missing = await client.post(
            "/login",
            data={"token": "employee", "company_id": "company-b", "csrf_token": _csrf(page)},
        )
        assert missing.status_code == 401
        assert "Choose a registered employee" in missing.text

        mismatched = await client.post(
            "/login",
            data={
                "token": "employee", "company_id": "company-b",
                "employee_id": "employee-a1", "csrf_token": _csrf(page),
            },
        )
        assert mismatched.status_code == 401
        assert "development token was refused" in mismatched.text

    _run(flow)


def test_company_choice_cannot_be_used_with_another_role_or_unknown_company() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        page = await client.get("/login")
        for token, company_id, expected in (
            ("employee", "company-b", "Choose a registered employee"),
            ("credit-manager", "missing", "development token was refused"),
        ):
            response = await client.post(
                "/login",
                data={"token": token, "company_id": company_id, "csrf_token": _csrf(page)},
            )
            assert response.status_code == 401
            assert expected.lower() in response.text.lower()
    _run(flow)


def test_product_owner_sees_company_and_policy_management_pages() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-owner-token")
        home = await client.get("/")
        assert 'href="/companies"' in home.text
        assert "Pool coverage" in home.text
        assert "Registered companies" in home.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in home.text
        assert 'href="/credits"' not in home.text
        companies = await client.get("/companies")
        assert companies.status_code == 200
        assert "Register company" in companies.text
        assert "Company A" in companies.text
        assert "<script>alert(1)</script>" not in companies.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in companies.text
        assert "Upload a draft" in (await client.get("/policies")).text
        assert (await client.get("/credits")).status_code == 403
    _run(flow)


def test_token_never_appears_in_rendered_pages() -> None:
    token = "secret-manager-token"
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, token)
        for path in ("/", "/credits", "/chat", "/settings"):
            response = await client.get(path)
            assert response.status_code == 200
            assert token not in response.text
    _run(flow)


def test_chat_page_and_grounded_reply() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        page = await client.get("/chat")
        assert page.status_code == 200
        assert "Coming soon" not in page.text.split('href="/chat"')[1].split("</a>")[0]
        assert 'name="question"' in page.text
        response = await client.post(
            "/chat",
            data={"question": "How much leave?", "csrf_token": _csrf(page)},
        )
        assert response.status_code == 200
        assert "Employees receive 20 days" in response.text
        assert "version 2" not in response.text and "page 3" not in response.text
        assert "Source:" not in response.text
        assert "<script>alert(1)</script>" not in response.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text

        no_match = await client.post(
            "/chat", data={"question": "no-match", "csrf_token": _csrf(page)},
        )
        assert "I don&#39;t know" in no_match.text
        no_credits = await client.post(
            "/chat", data={"question": "no-credits", "csrf_token": _csrf(page)},
        )
        assert no_credits.status_code == 409
        assert "need more credits" in no_credits.text
        assert "internal balance data" not in no_credits.text
    _run(flow)


def test_chat_forwards_only_four_short_history_messages() -> None:
    forwarded = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/chat/ask":
            forwarded.append(json.loads(request.content))
        return _agent_handler(request)

    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        page = await client.get("/chat")
        history = [
            {"role": "user" if number % 2 == 0 else "assistant", "content": "x" * 600}
            for number in range(6)
        ]
        response = await client.post(
            "/chat",
            data={"question": "what about sick leave?", "history": json.dumps(history), "csrf_token": _csrf(page)},
        )
        assert response.status_code == 200
        assert forwarded[0] == {
            "question": "what about sick leave?",
            "history": [{"role": item["role"], "content": "x" * 500} for item in history[-4:]],
        }

        await client.post(
            "/chat", data={"question": "What is annual leave?", "csrf_token": _csrf(page)},
        )
        assert forwarded[1] == {"question": "What is annual leave?", "history": []}

    settings = DashboardSettings(
        agent_api_url="http://agent.test",
        dashboard_session_secret="test-secret-with-more-than-24-characters",
        dashboard_cookie_secure=False,
    )

    async def run() -> None:
        app = create_app(settings, agent_transport=httpx.MockTransport(handler))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://dashboard.test",
        ) as client:
            await flow(client)

    asyncio.run(run())


def test_chat_requires_csrf_and_valid_question() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        page = await client.get("/chat")
        invalid = await client.post(
            "/chat", data={"question": "   ", "csrf_token": _csrf(page)},
        )
        assert invalid.status_code == 422
        rejected = await client.post(
            "/chat", data={"question": "leave", "csrf_token": "tampered"},
        )
        assert rejected.status_code == 403
    _run(flow)


def test_forbidden_action_and_bad_csrf_show_plain_errors() -> None:
    async def flow(client: httpx.AsyncClient) -> None:
        await _login(client, "secret-employee-token")
        page = await client.get("/")
        forbidden = await client.post(
            "/credits/assign",
            data={
                "employee_id": "employee-a1",
                "amount": "5",
                "csrf_token": _csrf(page),
            },
        )
        assert forbidden.status_code == 403
        assert "do not have permission" in forbidden.text
        assert "raw permission details" not in forbidden.text

        register_forbidden = await client.post(
            "/employees/register",
            data={"name": "New Colleague", "csrf_token": _csrf(page)},
        )
        assert register_forbidden.status_code == 403
        assert "do not have permission" in register_forbidden.text

        csrf_failure = await client.post(
            "/logout",
            data={"csrf_token": "tampered"},
        )
        assert csrf_failure.status_code == 403
        assert "form expired or was invalid" in csrf_failure.text
    _run(flow)
