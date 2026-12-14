"""Server-rendered FastAPI dashboard for administrative workflows."""

from dataclasses import dataclass
import json
import secrets
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode
from uuid import UUID

import httpx
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dashboard.client import AgentUnavailable, request_agent
from dashboard.config import DashboardSettings, get_dashboard_settings
from dashboard.security import read_signed_value, sign_value


BASE_DIRECTORY = Path(__file__).resolve().parent
SESSION_COOKIE = "hcm_dashboard_session"
CSRF_COOKIE = "hcm_dashboard_csrf"
KNOWN_ROLES = {"employee", "manager", "hr", "credit_manager", "product_owner"}
ROLE_LABELS = {
    "employee": "Employee",
    "manager": "Manager",
    "hr": "HR",
    "credit_manager": "Admin company",
    "product_owner": "Product owner",
}
SAFE_MESSAGES = {
    "bad_input": "Please check the form values and try again.",
    "file_too_big": "The policy file is too big.",
    "forbidden": "You do not have permission to do that.",
    "not_enough_credits": "There are not enough credits in the company pool.",
    "chat_credits": "You need more credits to search policies.",
    "not_found": "The requested item was not found.",
    "service_unavailable": "The service could not complete the request. Please try again.",
    "wrong_file_type": "Only PDF and Word policy files are allowed.",
    "connection_test_failed": "Connection test failed. Check the API key, model ID, and provider availability.",
}
SAFE_NOTICES = {
    "company_registered": "Company registered.",
    "credits_added": "Credits added to the company pool.",
    "credits_assigned": "Credits assigned to the employee.",
    "employee_registered": "Employee registered. You can now assign credits.",
    "policy_activated": "Policy activated.",
    "policy_uploaded": "Policy uploaded as a draft.",
    "model_updated": "Active model updated.",
    "company_model_settings_updated": "Company model settings updated.",
    "company_light_model_updated": "Company model updated.",
    "company_routing_updated": "Company routing updated.",
    "provider_connection_updated": "Provider connection saved. Use Test Connection to verify it.",
    "connection_test_ok": "Connection test succeeded.",
}

templates = Jinja2Templates(directory=BASE_DIRECTORY / "templates")


@dataclass(frozen=True)
class DashboardSession:
    token: str
    identity: dict[str, str]


class LoginRequired(RuntimeError):
    pass


class DashboardForbidden(RuntimeError):
    def __init__(self, session: DashboardSession) -> None:
        self.session = session


class CsrfRejected(RuntimeError):
    pass


def create_app(
    settings: DashboardSettings | None = None,
    *,
    agent_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    dashboard = FastAPI(title="HCM Administration Dashboard")
    dashboard.state.dashboard_settings = settings or get_dashboard_settings()
    dashboard.state.agent_transport = agent_transport
    dashboard.mount(
        "/static",
        StaticFiles(directory=BASE_DIRECTORY / "static"),
        name="static",
    )
    _register_routes(dashboard)
    _register_error_handlers(dashboard)
    return dashboard


def _register_routes(dashboard: FastAPI) -> None:
    @dashboard.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request) -> Response:
        companies = await _development_companies(request)
        employees = await _development_employees(request)
        return _render(
            request, "login.html", page_title="Development login",
            companies=companies, employees=employees,
        )

    @dashboard.post("/login", response_class=HTMLResponse)
    async def login(
        request: Request,
        token: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
        company_id: Annotated[str, Form()] = "",
        employee_id: Annotated[str, Form()] = "",
    ) -> Response:
        _check_csrf(request, csrf_token)
        candidate = token.strip()
        selected_company = company_id.strip()
        selected_employee = employee_id.strip()
        if candidate == "credit-manager" and selected_company:
            candidate = f"credit-manager:{selected_company}"
        elif candidate == "employee" and selected_employee:
            candidate = f"employee:{selected_employee}"
        if (
            not candidate
            or (selected_employee and not candidate.startswith("employee:"))
            or (candidate == "employee" and selected_company)
        ):
            return _render(
                request,
                "login.html",
                status_code=401,
                page_title="Development login",
                error=(
                    "Choose a registered employee for this company."
                    if candidate == "employee" and selected_company
                    else "The development token was refused."
                ),
                companies=await _development_companies(request),
                employees=await _development_employees(request),
            )
        try:
            response = await request_agent(request, "GET", "/me", candidate)
        except AgentUnavailable:
            return _render(
                request,
                "login.html",
                status_code=503,
                page_title="Development login",
                error=SAFE_MESSAGES["service_unavailable"],
                companies=await _development_companies(request),
                employees=await _development_employees(request),
            )
        if response.status_code >= 500:
            return _render(
                request,
                "login.html",
                status_code=503,
                page_title="Development login",
                error=SAFE_MESSAGES["service_unavailable"],
                companies=await _development_companies(request),
                employees=await _development_employees(request),
            )
        identity = _read_identity(response)
        if identity is None or (
            selected_company
            and (identity["role"] not in {"credit_manager", "employee"} or identity["company_id"] != selected_company)
        ) or (
            selected_employee and (identity["role"] != "employee" or identity["user_id"] != selected_employee)
        ):
            return _render(
                request,
                "login.html",
                status_code=401,
                page_title="Development login",
                error="The development token was refused.",
                companies=await _development_companies(request),
                employees=await _development_employees(request),
            )

        redirect = RedirectResponse("/", status_code=303)
        settings = request.app.state.dashboard_settings
        redirect.set_cookie(
            SESSION_COOKIE,
            sign_value(
                candidate,
                settings.dashboard_session_secret.get_secret_value(),
            ),
            httponly=True,
            secure=settings.dashboard_cookie_secure,
            samesite="lax",
            path="/",
        )
        return redirect

    @dashboard.post("/logout")
    async def logout(
        request: Request,
        csrf_token: Annotated[str, Form()],
    ) -> Response:
        _check_csrf(request, csrf_token)
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(CSRF_COOKIE, path="/")
        return response

    @dashboard.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> Response:
        session = await _authenticated_session(request)
        role = session.identity["role"]
        insights: dict[str, Any] = {}
        errors: list[str] = []
        if role == "product_owner":
            companies, error = await _get_json(request, session, "/admin/companies", [])
            if error:
                errors.append(error)
            low = sorted(
                (company for company in companies if company["credit_pool"] < 100),
                key=lambda company: company["credit_pool"],
            )
            insights = {
                "companies": len(companies),
                "pool_credits": sum(company["credit_pool"] for company in companies),
                "low_pools": len(low),
                "empty_pools": sum(company["credit_pool"] == 0 for company in companies),
                "coverage": round((len(companies) - len(low)) / len(companies) * 100) if companies else 0,
                "lowest": low[:5],
            }
        elif role == "credit_manager":
            pools, pool_error = await _get_json(request, session, "/credits/pool", [])
            employees, employee_error = await _get_json(request, session, "/company/employees", [])
            policies, policy_error = await _get_json(request, session, "/policies", [])
            errors.extend(error for error in (pool_error, employee_error, policy_error) if error)
            people = [employee for employee in employees if employee["role"] == "employee"]
            pool = pools[0]["credit_pool"] if pools else 0
            employee_credits = sum(employee["credit_balance"] for employee in people)
            available = pool + employee_credits
            insights = {
                "pool": pool,
                "employees": len(people),
                "without_credits": sum(employee["credit_balance"] == 0 for employee in people),
                "active_policies": sum(policy["status"] == "active" for policy in policies),
                "employee_credits": employee_credits,
                "available": available,
                "pool_share": round(pool / available * 100) if available else 0,
                "lowest": sorted(people, key=lambda employee: employee["credit_balance"])[:4],
            }
        elif role == "employee":
            balance, balance_error = await _get_json(request, session, "/credits/me", {})
            prices, price_error = await _get_json(request, session, "/credits/prices", {})
            errors.extend(error for error in (balance_error, price_error) if error)
            credits = balance.get("balance", 0)
            price = prices.get("Standard")
            insights = {
                "balance": credits,
                "searches": credits // price if isinstance(price, int) and price > 0 else None,
                "price": price,
            }
        credit_balance = insights.get("balance") if role == "employee" else insights.get("pool")
        return _render(
            request,
            "home.html",
            identity=session.identity,
            page_title="Dashboard",
            insights=insights,
            insights_ready=not errors and role in {"product_owner", "credit_manager", "employee"},
            error=" ".join(dict.fromkeys(SAFE_MESSAGES[error] for error in errors)) or None,
            credit_balance=credit_balance if not errors and isinstance(credit_balance, int) and credit_balance >= 0 else None,
        )

    @dashboard.get("/companies", response_class=HTMLResponse)
    async def companies(request: Request) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        records, error = await _get_json(request, session, "/admin/companies", [])
        return _render(
            request,
            "companies.html",
            identity=session.identity,
            page_title="Companies",
            companies=records,
            error=_message(request, error),
            notice=_notice(request),
        )

    @dashboard.post("/companies/register")
    async def register_company(
        request: Request,
        name: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        if not name.strip():
            return _redirect("/companies", error="bad_input")
        error = await _send_json(
            request,
            session,
            "POST",
            "/admin/companies",
            {"name": name.strip()},
        )
        return _redirect(
            "/companies",
            error=error,
            notice=None if error else "company_registered",
        )

    @dashboard.post("/companies/{company_id}/credits")
    async def give_company_credits(
        request: Request,
        company_id: str,
        amount: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        whole_amount = _positive_whole_number(amount)
        if whole_amount is None or not company_id.strip():
            return _redirect("/companies", error="bad_input")
        error = await _send_json(
            request,
            session,
            "POST",
            f"/admin/companies/{quote(company_id, safe='')}/credits",
            {"amount": whole_amount},
        )
        return _redirect(
            "/companies",
            error=error,
            notice=None if error else "credits_added",
        )

    @dashboard.get("/owner/usage", response_class=HTMLResponse)
    async def owner_usage_page(request: Request) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        filters = {
            key: request.query_params.get(key, "")[:100]
            for key in ("company_id", "provider", "model_name", "level", "task_type", "date_from", "date_to")
        }
        try:
            page = max(1, min(100_000, int(request.query_params.get("page", "1"))))
        except ValueError:
            page = 1
        query = urlencode({key: value for key, value in filters.items() if value})
        suffix = f"?{query}" if query else ""
        list_query = urlencode({**{key: value for key, value in filters.items() if value}, "page": page})
        records, records_error = await _get_json(
            request, session, f"/owner/usage?{list_query}", {"items": [], "total": 0},
        )
        summary, summary_error = await _get_json(
            request, session, f"/owner/usage/summary{suffix}", {"totals": {}, "by_model_company_day": []},
        )
        alerts, alerts_error = await _get_json(request, session, "/owner/usage/alerts", [])
        credit_query = urlencode({key: filters[key] for key in ("company_id", "date_from", "date_to") if filters[key]})
        credits, credits_error = await _get_json(
            request, session, f"/owner/usage/credits{'?' + credit_query if credit_query else ''}", [],
        )
        error = next((item for item in (records_error, summary_error, alerts_error, credits_error) if item), None)
        return _render(
            request, "owner_usage.html", identity=session.identity,
            page_title="Credit and model usage", records=records, summary=summary,
            alerts=alerts, credits=credits, filters=filters, current_page=page,
            credit_dates=urlencode({key: filters[key] for key in ("date_from", "date_to") if filters[key]}),
            previous_url=("/owner/usage?" + urlencode({**filters, "page": page - 1})) if page > 1 else None,
            next_url=("/owner/usage?" + urlencode({**filters, "page": page + 1}))
                if page * records.get("page_size", 50) < records.get("total", 0) else None,
            error=_message(request, error),
        )

    @dashboard.get("/owner/usage/credits/{company_id}", response_class=HTMLResponse)
    async def owner_company_credit_usage(request: Request, company_id: str) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        dates = urlencode({key: request.query_params[key][:100] for key in ("date_from", "date_to")
                           if request.query_params.get(key)})
        detail, error = await _get_json(
            request, session,
            f"/owner/usage/credits/{quote(company_id, safe='')}{'?' + dates if dates else ''}", {},
        )
        return _render(
            request, "owner_credit_usage.html", identity=session.identity,
            page_title="Company credit usage", detail=detail, error=_message(request, error),
        )

    @dashboard.get("/owner/credits", response_class=HTMLResponse)
    async def owner_credit_history(request: Request) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        filters = {
            key: request.query_params.get(key, "")[:200]
            for key in ("company_id", "user_id", "date_from", "date_to")
        }
        query = urlencode({key: value for key, value in filters.items() if value})
        path = "/credits/ledger" + (f"?{query}" if query else "")
        entries, error = await _get_json(request, session, path, [])
        return _render(request, "owner_credits.html", identity=session.identity,
                       page_title="Credit history", entries=entries,
                       filters=filters, error=_message(request, error))

    @dashboard.get("/credits", response_class=HTMLResponse)
    async def credits(request: Request) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager", "employee")
        identity = session.identity
        errors: list[str] = []
        context: dict[str, Any] = {
            "identity": identity,
            "page_title": "Company credits" if identity["role"] == "credit_manager" else "My credits",
            "notice": _notice(request),
        }
        if identity["role"] == "credit_manager":
            pools, pool_error = await _get_json(request, session, "/credits/pool", [])
            employees, employee_error = await _get_json(
                request,
                session,
                "/company/employees",
                [],
            )
            context.update(pools=pools, employees=employees)
            for error in (pool_error, employee_error):
                if error:
                    errors.append(SAFE_MESSAGES[error])
        else:
            balance, balance_error = await _get_json(
                request,
                session,
                "/credits/me",
                {},
            )
            context["balance"] = balance
            if balance_error:
                errors.append(SAFE_MESSAGES[balance_error])
        requested_error = _message(request, request.query_params.get("error"))
        if requested_error:
            errors.append(requested_error)
        context["error"] = " ".join(dict.fromkeys(errors)) or None
        return _render(request, "credits.html", **context)

    @dashboard.post("/credits/assign")
    async def assign_credits(
        request: Request,
        employee_id: Annotated[str, Form()],
        amount: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager")
        _check_csrf(request, csrf_token)
        whole_amount = _positive_whole_number(amount)
        if whole_amount is None or not employee_id.strip():
            return _redirect("/credits", error="bad_input")
        error = await _send_json(
            request,
            session,
            "POST",
            "/credits/assign",
            {"employee_id": employee_id.strip(), "amount": whole_amount},
        )
        return _redirect(
            "/credits",
            error=error,
            notice=None if error else "credits_assigned",
        )

    @dashboard.post("/employees/register")
    async def register_employee(
        request: Request,
        name: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager")
        _check_csrf(request, csrf_token)
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 200:
            return _redirect("/credits", error="bad_input")
        error = await _send_json(
            request,
            session,
            "POST",
            "/company/employees",
            {"name": clean_name},
        )
        return _redirect(
            "/credits",
            error=error,
            notice=None if error else "employee_registered",
        )

    @dashboard.get("/policies", response_class=HTMLResponse)
    async def policies(request: Request) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager", "product_owner")
        records, error = await _get_json(request, session, "/policies", [])
        return _render(
            request,
            "policies.html",
            identity=session.identity,
            page_title="Policies",
            policies=records,
            can_manage=session.identity["role"] in {"credit_manager", "product_owner"},
            error=_message(request, error),
            notice=_notice(request),
        )

    @dashboard.post("/policies/upload")
    async def upload_policy(
        request: Request,
        name: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
        file: Annotated[UploadFile, File()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager", "product_owner")
        _check_csrf(request, csrf_token)
        if not name.strip() or not file.filename:
            return _redirect("/policies", error="bad_input")
        try:
            response = await request_agent(
                request,
                "POST",
                "/policies/upload",
                session.token,
                data={"name": name.strip()},
                files={
                    "file": (
                        file.filename,
                        await file.read(),
                        file.content_type or "application/octet-stream",
                    )
                },
            )
            error = _response_error(response)
        except AgentUnavailable:
            error = "service_unavailable"
        return _redirect(
            "/policies",
            error=error,
            notice=None if error else "policy_uploaded",
        )

    @dashboard.post("/policies/{policy_id}/activate")
    async def activate_policy(
        request: Request,
        policy_id: UUID,
        csrf_token: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager", "product_owner")
        _check_csrf(request, csrf_token)
        error = await _send_json(
            request,
            session,
            "POST",
            f"/policies/{policy_id}/activate",
            None,
        )
        return _redirect(
            "/policies",
            error=error,
            notice=None if error else "policy_activated",
        )

    @dashboard.get("/policies/{policy_id}/download")
    async def download_policy(request: Request, policy_id: UUID) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "credit_manager", "product_owner")
        try:
            upstream = await request_agent(
                request,
                "GET",
                f"/policies/{policy_id}/file",
                session.token,
            )
        except AgentUnavailable:
            return _redirect("/policies", error="service_unavailable")
        error = _response_error(upstream)
        if error:
            return _redirect("/policies", error=error)
        return Response(
            content=upstream.content,
            media_type=upstream.headers.get("content-type", "application/octet-stream"),
            headers={
                "Content-Disposition": upstream.headers.get(
                    "content-disposition",
                    "attachment; filename=policy-document",
                )
            },
        )

    @dashboard.get("/chat", response_class=HTMLResponse)
    async def chat_page(request: Request) -> Response:
        session = await _authenticated_session(request)
        return _render(
            request,
            "chat.html",
            identity=session.identity,
            page_title="Chat",
        )

    @dashboard.post("/chat", response_class=HTMLResponse)
    async def chat_message(
        request: Request,
        question: Annotated[str, Form()],
        csrf_token: Annotated[str, Form()],
        history: Annotated[str, Form()] = "[]",
    ) -> Response:
        session = await _authenticated_session(request)
        _check_csrf(request, csrf_token)
        question = question.strip()
        if not question or len(question) > 2000:
            return _render(
                request, "chat.html", identity=session.identity,
                page_title="Chat", error=SAFE_MESSAGES["bad_input"],
                status_code=422,
            )
        try:
            messages = json.loads(history)
            if not isinstance(messages, list):
                raise ValueError
            messages = [
                {"role": message["role"], "content": message["content"][:500]}
                for message in messages[-4:]
                if isinstance(message, dict)
                and message.get("role") in {"user", "assistant"}
                and isinstance(message.get("content"), str)
            ]
        except (ValueError, TypeError):
            messages = []
        upstream = None
        try:
            upstream = await request_agent(
                request, "POST", "/chat/ask", session.token,
                json={"question": question, "history": messages},
            )
        except AgentUnavailable:
            error = "service_unavailable"
        else:
            error = "chat_credits" if upstream.status_code == 409 else _response_error(upstream)
        if error:
            return _render(
                request, "chat.html", identity=session.identity,
                page_title="Chat", question=question,
                error=SAFE_MESSAGES[error], status_code=upstream.status_code if upstream is not None else 503,
            )
        try:
            answer = upstream.json()
            if not isinstance(answer["answer"], str) or not isinstance(answer["sources"], list):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return _render(
                request, "chat.html", identity=session.identity,
                page_title="Chat", question=question,
                error=SAFE_MESSAGES["service_unavailable"], status_code=503,
            )
        return _render(
            request, "chat.html", identity=session.identity,
            page_title="Chat", question=question, reply=answer,
        )

    @dashboard.get("/exports/jobs/{job_id}")
    async def export_status(request: Request, job_id: UUID) -> Response:
        session = await _authenticated_session(request)
        try:
            upstream = await request_agent(
                request, "GET", f"/exports/jobs/{job_id}", session.token,
            )
        except AgentUnavailable:
            return JSONResponse({"detail": "Export service is unavailable"}, status_code=503)
        try:
            payload = upstream.json()
        except ValueError:
            return JSONResponse({"detail": "Export service is unavailable"}, status_code=503)
        return JSONResponse(payload, status_code=upstream.status_code,
                            headers={"Cache-Control": "no-store"})

    @dashboard.get("/exports/jobs/{job_id}/content")
    async def export_content(request: Request, job_id: UUID) -> Response:
        session = await _authenticated_session(request)
        try:
            upstream = await request_agent(
                request, "GET", f"/exports/jobs/{job_id}/content", session.token,
            )
        except AgentUnavailable:
            return Response("Export service is unavailable", status_code=503)
        if upstream.status_code != 200:
            return Response("Export is unavailable", status_code=upstream.status_code)
        return Response(
            upstream.content,
            media_type=upstream.headers.get("content-type", "application/octet-stream"),
            headers={
                "Content-Disposition": upstream.headers.get("content-disposition", "attachment"),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'",
            },
        )

    @dashboard.get("/owner/settings", response_class=HTMLResponse)
    async def owner_settings_page(request: Request) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        settings_data, error = await _get_json(
            request, session, "/owner/settings",
            {"models": [], "company_settings": [], "companies": []},
        )
        company_id = request.query_params.get("company_id", "")
        routing_data = None
        if company_id and any(company["id"] == company_id for company in settings_data["companies"]):
            routing_data, routing_error = await _get_json(
                request, session,
                f"/owner/settings/companies/{quote(company_id, safe='')}/routing", None,
            )
            error = error or routing_error
        return _render(
            request, "owner_settings.html", identity=session.identity,
            page_title="Model settings", settings_data=settings_data,
            selected_company_id=company_id, routing_data=routing_data,
            error=_message(request, error), notice=_notice(request),
        )

    @dashboard.post("/owner/settings/companies/{company_id}/connections")
    async def owner_save_connection(
        request: Request, company_id: str,
        csrf_token: Annotated[str, Form()], provider: Annotated[str, Form()],
        display_name: Annotated[str, Form()], api_key: Annotated[str, Form()],
        connection_id: Annotated[str, Form()] = "",
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        base = f"/owner/settings/companies/{quote(company_id, safe='')}/connections"
        existing = _positive_whole_number(connection_id) if connection_id else None
        if connection_id and existing is None:
            return _redirect(f"/owner/settings?company_id={quote(company_id, safe='')}", error="bad_input")
        error = await _send_json(request, session, "PUT" if existing else "POST",
                                 f"{base}/{existing}" if existing else base,
                                 {"provider": provider, "display_name": display_name, "api_key": api_key})
        return _redirect(f"/owner/settings?company_id={quote(company_id, safe='')}",
                         error=error, notice=None if error else "provider_connection_updated")

    @dashboard.post("/owner/settings/companies/{company_id}/connections/{connection_id}/test")
    async def owner_test_connection(
        request: Request, company_id: str, connection_id: int,
        csrf_token: Annotated[str, Form()], model_name: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        path = f"/owner/settings/companies/{quote(company_id, safe='')}/connections/{connection_id}/test"
        try:
            response = await request_agent(request, "POST", path, session.token,
                                           json={"model_name": model_name})
            error = _response_error(response)
            notice = "connection_test_ok" if not error and response.json().get("success") else None
            error = error or ("connection_test_failed" if notice is None else None)
        except (AgentUnavailable, ValueError):
            error, notice = "service_unavailable", None
        return _redirect(f"/owner/settings?company_id={quote(company_id, safe='')}",
                         error=error, notice=notice)

    @dashboard.post("/owner/settings/companies/{company_id}/routing/{tier}")
    async def owner_save_assignment(
        request: Request, company_id: str, tier: str,
        csrf_token: Annotated[str, Form()], connection_id: Annotated[str, Form()],
        model_name: Annotated[str, Form()],
        fallback_max_complexity: Annotated[str, Form()] = "",
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        connection = _positive_whole_number(connection_id)
        if tier not in {"simple", "medium", "complex", "fallback"} or connection is None:
            return _redirect(f"/owner/settings?company_id={quote(company_id, safe='')}", error="bad_input")
        error = await _send_json(request, session, "PUT",
                                 f"/owner/settings/companies/{quote(company_id, safe='')}/routing/{tier}",
                                 {"connection_id": connection, "model_name": model_name,
                                  "fallback_max_complexity": fallback_max_complexity or None})
        return _redirect(f"/owner/settings?company_id={quote(company_id, safe='')}",
                         error=error, notice=None if error else "company_routing_updated")

    @dashboard.post("/owner/settings/models")
    async def update_model(
        request: Request,
        csrf_token: Annotated[str, Form()],
        level: Annotated[str, Form()],
        provider: Annotated[str, Form()],
        model_name: Annotated[str, Form()],
        input_price_per_1k: Annotated[str, Form()],
        output_price_per_1k: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        if level not in {"light", "strong"}:
            return _redirect("/owner/settings", error="bad_input")
        error = await _send_json(
            request, session, "PUT", f"/owner/settings/models/{level}",
            {"provider": provider, "model_name": model_name,
             "input_price_per_1k": input_price_per_1k or None,
             "output_price_per_1k": output_price_per_1k or None},
        )
        return _redirect("/owner/settings", error=error,
                         notice=None if error else "model_updated")

    @dashboard.post("/owner/settings/companies/{company_id}")
    async def update_company_model_settings(
        request: Request, company_id: str,
        csrf_token: Annotated[str, Form()],
        strong_allowed: Annotated[str | None, Form()] = None,
        auto_fallback: Annotated[str | None, Form()] = None,
        strong_for_personal_data: Annotated[str | None, Form()] = None,
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        error = await _send_json(
            request, session, "PUT",
            f"/owner/settings/companies/{quote(company_id, safe='')}",
            {"strong_allowed": strong_allowed == "on",
             "auto_fallback": auto_fallback == "on",
             "strong_for_personal_data": strong_for_personal_data == "on"},
        )
        return _redirect("/owner/settings", error=error,
                         notice=None if error else "company_model_settings_updated")

    @dashboard.post("/owner/settings/companies/{company_id}/light-model")
    async def update_company_light_model(
        request: Request, company_id: str,
        csrf_token: Annotated[str, Form()],
        light_model_id: Annotated[str, Form()],
    ) -> Response:
        session = await _authenticated_session(request)
        _require_role(session, "product_owner")
        _check_csrf(request, csrf_token)
        model_id = _positive_whole_number(light_model_id) if light_model_id else None
        if light_model_id and model_id is None:
            return _redirect("/owner/settings", error="bad_input")
        error = await _send_json(
            request, session, "PUT",
            f"/owner/settings/companies/{quote(company_id, safe='')}/light-model",
            {"light_model_id": model_id},
        )
        return _redirect("/owner/settings", error=error,
                         notice=None if error else "company_light_model_updated")

    @dashboard.get("/settings", response_class=HTMLResponse)
    async def settings_placeholder(request: Request) -> Response:
        session = await _authenticated_session(request)
        return _render(
            request,
            "placeholder.html",
            identity=session.identity,
            page_title="Admin settings",
            placeholder="Admin settings are not part of this stage.",
        )


def _register_error_handlers(dashboard: FastAPI) -> None:
    @dashboard.exception_handler(LoginRequired)
    async def login_required(request: Request, error: LoginRequired) -> Response:
        del error
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @dashboard.exception_handler(DashboardForbidden)
    async def dashboard_forbidden(
        request: Request,
        error: DashboardForbidden,
    ) -> Response:
        return _render(
            request,
            "error.html",
            status_code=403,
            identity=error.session.identity,
            page_title="No permission",
            error=SAFE_MESSAGES["forbidden"],
        )

    @dashboard.exception_handler(CsrfRejected)
    async def csrf_rejected(request: Request, error: CsrfRejected) -> Response:
        del error
        return _render(
            request,
            "error.html",
            status_code=403,
            page_title="Request refused",
            error="The form expired or was invalid. Reload the page and try again.",
        )

    @dashboard.exception_handler(AgentUnavailable)
    async def agent_unavailable(
        request: Request,
        error: AgentUnavailable,
    ) -> Response:
        del error
        return _render(
            request,
            "error.html",
            status_code=503,
            page_title="Service unavailable",
            error=SAFE_MESSAGES["service_unavailable"],
        )


async def _authenticated_session(request: Request) -> DashboardSession:
    settings = request.app.state.dashboard_settings
    token = read_signed_value(
        request.cookies.get(SESSION_COOKIE),
        settings.dashboard_session_secret.get_secret_value(),
    )
    if token is None:
        raise LoginRequired
    response = await request_agent(request, "GET", "/me", token)
    identity = _read_identity(response)
    if identity is None:
        raise LoginRequired
    return DashboardSession(token=token, identity=identity)


async def _development_companies(request: Request) -> list[dict[str, str]]:
    """Read the mock-only company choices without exposing the test token in HTML."""

    try:
        response = await request_agent(request, "GET", "/dev/companies", "credit-manager")
        if response.status_code != 200:
            return []
        companies = response.json()
    except (AgentUnavailable, ValueError):
        return []
    if not isinstance(companies, list):
        return []
    return [
        {"id": company["id"], "name": company["name"]}
        for company in companies
        if isinstance(company, dict)
        and isinstance(company.get("id"), str)
        and isinstance(company.get("name"), str)
    ]


async def _development_employees(request: Request) -> list[dict[str, str]]:
    """Read mock-only employee choices for the development login form."""

    try:
        response = await request_agent(request, "GET", "/dev/employees", "credit-manager")
        if response.status_code != 200:
            return []
        employees = response.json()
    except (AgentUnavailable, ValueError):
        return []
    if not isinstance(employees, list):
        return []
    return [
        {"id": employee["id"], "name": employee["name"], "company_id": employee["company_id"]}
        for employee in employees
        if isinstance(employee, dict)
        and isinstance(employee.get("id"), str)
        and isinstance(employee.get("name"), str)
        and isinstance(employee.get("company_id"), str)
    ]


def _read_identity(response: httpx.Response) -> dict[str, str] | None:
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    user_id = data.get("user_id")
    company_id = data.get("company_id")
    role = data.get("role")
    if (
        not isinstance(user_id, str)
        or not user_id
        or not isinstance(company_id, str)
        or not company_id
        or role not in KNOWN_ROLES
    ):
        return None
    return {"user_id": user_id, "company_id": company_id, "role": role}


def _require_role(session: DashboardSession, *roles: str) -> None:
    if session.identity["role"] not in roles:
        raise DashboardForbidden(session)


async def _get_json(
    request: Request,
    session: DashboardSession,
    path: str,
    default: Any,
) -> tuple[Any, str | None]:
    try:
        response = await request_agent(request, "GET", path, session.token)
    except AgentUnavailable:
        return default, "service_unavailable"
    error = _response_error(response)
    if error:
        return default, error
    try:
        return response.json(), None
    except ValueError:
        return default, "service_unavailable"


async def _send_json(
    request: Request,
    session: DashboardSession,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> str | None:
    try:
        response = await request_agent(
            request,
            method,
            path,
            session.token,
            json=body,
        )
    except AgentUnavailable:
        return "service_unavailable"
    return _response_error(response)


def _response_error(response: httpx.Response) -> str | None:
    if 200 <= response.status_code < 300:
        return None
    if response.status_code == 401:
        raise LoginRequired
    return {
        400: "bad_input",
        403: "forbidden",
        404: "not_found",
        409: "not_enough_credits",
        413: "file_too_big",
        415: "wrong_file_type",
        422: "bad_input",
    }.get(response.status_code, "service_unavailable")


def _render(
    request: Request,
    template_name: str,
    *,
    status_code: int = 200,
    **context: Any,
) -> Response:
    settings = request.app.state.dashboard_settings
    secret = settings.dashboard_session_secret.get_secret_value()
    csrf_token = read_signed_value(request.cookies.get(CSRF_COOKIE), secret)
    new_csrf = csrf_token is None
    if csrf_token is None:
        csrf_token = secrets.token_urlsafe(32)
    context.update(
        csrf_token=csrf_token,
        role_labels=ROLE_LABELS,
    )
    response = templates.TemplateResponse(
        request=request,
        name=template_name,
        context=context,
        status_code=status_code,
    )
    if context.get("identity"):
        response.headers["Cache-Control"] = "no-store"
    if new_csrf:
        response.set_cookie(
            CSRF_COOKIE,
            sign_value(csrf_token, secret),
            httponly=True,
            secure=settings.dashboard_cookie_secure,
            samesite="lax",
            path="/",
        )
    return response


def _check_csrf(request: Request, supplied_token: str) -> None:
    settings = request.app.state.dashboard_settings
    expected = read_signed_value(
        request.cookies.get(CSRF_COOKIE),
        settings.dashboard_session_secret.get_secret_value(),
    )
    if expected is None or not secrets.compare_digest(expected, supplied_token):
        raise CsrfRejected


def _positive_whole_number(value: str) -> int | None:
    stripped = value.strip()
    if not stripped.isascii() or not stripped.isdigit():
        return None
    amount = int(stripped)
    return amount if amount > 0 else None


def _redirect(
    path: str,
    *,
    error: str | None = None,
    notice: str | None = None,
) -> RedirectResponse:
    query = {key: value for key, value in {"error": error, "notice": notice}.items() if value}
    location = f"{path}{'&' if '?' in path else '?'}{urlencode(query)}" if query else path
    return RedirectResponse(location, status_code=303)


def _message(request: Request, code: str | None) -> str | None:
    requested_code = code or request.query_params.get("error")
    return SAFE_MESSAGES.get(requested_code) if requested_code else None


def _notice(request: Request) -> str | None:
    return SAFE_NOTICES.get(request.query_params.get("notice", ""))


app = create_app()
