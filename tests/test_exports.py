"""Focused tests for export scoping and credit settlement."""

import asyncio
from io import BytesIO
from pathlib import Path
import shutil

import httpx
import pytest
from fastapi import Request

from app.agent.data_requests import parse_data_request
from app.auth import Identity, Role, get_current_user
import app.audit.middleware as audit_middleware
import app.api.chat as chat
import app.credits.rules as credit_rules
from app.main import app as agent_app
from app.exports.catalog import ExportDenied, ExportInputError, validate_query
import app.exports.backend as export_backend
from app.exports.service import ExportJob
from app.exports.settings import ExportSettings
from app.connectors.mock import MockCreditConnector
import app.exports.service as exports
import app.tools.runner as runner
import mock_server.main as mock_server
from mock_server.main import app as mock_app


EMPLOYEE = Identity(user_id="employee-a1", company_id="company-a", role=Role.EMPLOYEE)
OWNER = Identity(user_id="product-owner", company_id="platform", role=Role.PRODUCT_OWNER)
MANAGER = Identity(user_id="manager-leave-a", company_id="company-a", team_id="team-a", role=Role.MANAGER)
SETTINGS = ExportSettings(50, 1000, 2, 5, 5, 5)


@pytest.fixture
def mock_connector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for name in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(source / name, tmp_path / name)
    (tmp_path / "credit_ledger.jsonl").touch()
    monkeypatch.setattr(mock_server, "MockCreditConnector", lambda: MockCreditConnector(tmp_path))


def test_dataset_permission_and_filters() -> None:
    assert validate_query(EMPLOYEE, "leave_balances", {}) == {}
    assert validate_query(MANAGER, "leave_balances", {"leave_type": "annual"}) == {"leave_type": "annual"}
    assert validate_query(OWNER, "company_credits", {"credits_lt": 200}) == {"credits_lt": 200}
    with pytest.raises(ExportDenied):
        validate_query(EMPLOYEE, "company_credits", {})
    with pytest.raises(ExportInputError):
        validate_query(OWNER, "company_credits", {"company_id": "company-b"})
    with pytest.raises(ExportInputError):
        validate_query(OWNER, "company_credits", {"credits_lt": "200"})


def test_chat_request_uses_previous_question_for_format() -> None:
    request = parse_data_request("Excel", "Companies with less than 200 credits")
    assert request is not None
    assert request.dataset == "company_credits"
    assert request.filters == {"credits_lt": 200}
    assert request.format == "excel"


def test_product_owner_chat_creates_company_credit_excel_without_balance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for name in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(source / name, tmp_path / name)
    (tmp_path / "credit_ledger.jsonl").touch()
    connector = MockCreditConnector(tmp_path)
    connector.save_employee_balance(OWNER.user_id, 0)
    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: connector)

    async def count(user, dataset, filters):
        assert user == OWNER
        assert dataset == "company_credits"
        assert filters == {"credits_lt": 100}
        return {"count": 2, "columns": ["company_id", "company_name", "credits"]}

    async def rows(user, dataset, filters):
        assert user == OWNER
        assert dataset == "company_credits"
        assert filters == {"credits_lt": 100}
        return [
            {"company_id": "company-a", "company_name": "Company A", "credits": 70},
            {"company_id": "company-b", "company_name": "Company B", "credits": 80},
        ]

    async def settings():
        return SETTINGS

    async def audit(*_args, **_kwargs):
        return None

    def unexpected(*_args, **_kwargs):
        raise AssertionError("Product owner must not use a spendable credit balance")

    monkeypatch.setattr(exports, "fetch_count", count)
    monkeypatch.setattr(exports, "fetch_rows", rows)
    monkeypatch.setattr(exports, "read_export_settings", settings)
    monkeypatch.setattr(exports, "_audit", audit)
    monkeypatch.setattr(runner, "log_event", audit)
    monkeypatch.setattr(exports, "check_amount", unexpected)
    monkeypatch.setattr(exports, "charge", unexpected)
    exports._JOBS.clear()

    async def check():
        reply = await chat.ask_policy_question(chat.ChatQuestion(
            question="can you provide me the company which has less than 100 credits , in excel file"
        ), OWNER)
        assert "more credits" not in reply["answer"]
        job = exports.get_job(OWNER, exports.UUID(reply["export"]["job_id"]))
        assert job.task is not None
        await job.task
        assert job.status == "complete"
        from openpyxl import load_workbook
        sheet = load_workbook(BytesIO(job.content)).active
        assert list(sheet.values) == [
            ("company_id", "company_name", "credits"),
            ("company-a", "Company A", 70),
            ("company-b", "Company B", 80),
        ]

    asyncio.run(check())
    assert connector.get_employee_balance(OWNER.user_id)["balance"] == 0
    assert connector.get_ledger_entries() == []


def test_mock_count_hides_rows_and_enforces_scope(mock_connector: None) -> None:
    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://mock") as client:
            employee = await client.post(
                "/exports/leave_balances/count", json={"filters": {}},
                headers={"Authorization": "Bearer employee"},
            )
            assert employee.status_code == 200
            assert employee.json() == {
                "count": 1,
                "columns": ["employee_id", "employee_name", "leave_type", "balance"],
            }
            denied = await client.post(
                "/exports/company_credits/count", json={"filters": {}},
                headers={"Authorization": "Bearer employee"},
            )
            assert denied.status_code == 403
            zero = await client.post(
                "/exports/leave_balances/count", json={"filters": {}},
                headers={"Authorization": "Bearer employee", "X-Mock-Case": "zero_rows"},
            )
            assert zero.json()["count"] == 0
            failed = await client.post(
                "/exports/leave_balances/count", json={"filters": {}},
                headers={"Authorization": "Bearer employee", "X-Mock-Case": "no_permission"},
            )
            assert failed.status_code == 403
            manager = await client.post(
                "/exports/leave_balances/count", json={"filters": {}},
                headers={"Authorization": "Bearer manager"},
            )
            assert manager.json()["count"] == 2
            hr = await client.post(
                "/exports/leave_balances/count", json={"filters": {}},
                headers={"Authorization": "Bearer hr"},
            )
            assert hr.json()["count"] == 2

    asyncio.run(check())


def test_backend_uses_verified_token_and_validates_columns(
    mock_connector: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_client = httpx.AsyncClient

    def mock_client(**kwargs):
        return original_client(
            transport=httpx.ASGITransport(app=mock_app),
            base_url="http://mock", timeout=kwargs["timeout"],
        )

    monkeypatch.setattr(export_backend.httpx, "AsyncClient", mock_client)
    user = Identity(user_id="employee-a1", company_id="company-a", role=Role.EMPLOYEE)
    user._backend_token = "employee"

    async def check() -> None:
        counted = await export_backend.fetch_count(user, "leave_balances", {})
        assert counted == {"count": 1, "columns": ["employee_id", "employee_name", "leave_type", "balance"]}
        rows = await export_backend.fetch_rows(user, "leave_balances", {})
        assert len(rows) == 1
        assert rows[0]["employee_id"] == "employee-a1"

    asyncio.run(check())


def test_download_requires_current_team_and_role() -> None:
    job = ExportJob(
        id=exports.uuid4(), user_id=MANAGER.user_id, company_id=MANAGER.company_id,
        team_id="team-a", role=Role.MANAGER.value, dataset="leave_balances", format="table", count=1,
        columns=["employee_id", "employee_name", "leave_type", "balance"],
        expires_at=exports.datetime.now(exports.timezone.utc) + exports._TTL,
    )
    exports._JOBS[job.id] = job
    try:
        assert exports.get_job(MANAGER, job.id) is job
        moved = Identity(user_id=MANAGER.user_id, company_id="company-a", team_id="team-b", role=Role.MANAGER)
        with pytest.raises(exports.ExportNotFound):
            exports.get_job(moved, job.id)
        changed_role = Identity(user_id=MANAGER.user_id, company_id="company-a", team_id="team-a", role=Role.EMPLOYEE)
        with pytest.raises(exports.ExportNotFound):
            exports.get_job(changed_role, job.id)
    finally:
        exports._JOBS.pop(job.id)


def test_expired_job_content_is_removed() -> None:
    job = ExportJob(
        id=exports.uuid4(), user_id=EMPLOYEE.user_id, company_id=EMPLOYEE.company_id,
        team_id=None, role=Role.EMPLOYEE.value, dataset="leave_balances", format="csv",
        count=1, columns=["employee_id", "employee_name", "leave_type", "balance"],
        expires_at=exports.datetime.now(exports.timezone.utc) + exports._TTL,
        status="complete", content=b"private row",
    )
    exports._JOBS[job.id] = job
    exports._expire_job(job.id)
    with pytest.raises(exports.ExportNotFound):
        exports.get_job(EMPLOYEE, job.id)


def test_mock_slow_server_case(mock_connector: None) -> None:
    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://mock") as client:
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.01):
                    await client.post(
                        "/exports/leave_balances/count", json={"filters": {}},
                        headers={"Authorization": "Bearer employee", "X-Mock-Case": "slow_server"},
                    )

    asyncio.run(check())


def test_table_is_built_in_code_without_tool_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    async def count(*_args):
        events.append("count")
        return {"count": 1, "columns": ["employee_id", "employee_name", "leave_type", "balance"]}

    async def rows(*_args):
        events.append("rows")
        return [{"employee_id": "employee-a1", "employee_name": "<script>alert(1)</script>",
                 "leave_type": "annual", "balance": 8}]

    async def settings():
        return SETTINGS

    async def charged(*_args, **_kwargs):
        events.append("charge")
        return {"id": "debit-1"}

    async def audit(*_args):
        events.append("audit")

    monkeypatch.setattr(exports, "fetch_count", count)
    monkeypatch.setattr(exports, "fetch_rows", rows)
    monkeypatch.setattr(exports, "read_export_settings", settings)
    monkeypatch.setattr(exports, "check_amount", lambda *_: True)
    monkeypatch.setattr(exports, "charge", charged)
    monkeypatch.setattr(exports, "_audit", audit)
    exports._JOBS.clear()

    async def check() -> None:
        started = await exports.create_job(EMPLOYEE, "leave_balances", {}, "table")
        assert "rows" not in started
        assert "script" not in str(started)
        job = exports.get_job(EMPLOYEE, exports.UUID(started["job_id"]))
        await job.task
        assert job.status == "complete"
        assert b"&lt;script&gt;alert(1)&lt;/script&gt;" in job.content
        assert b"<script>" not in job.content
        assert events.index("count") < events.index("rows") < events.index("charge")
        assert events.count("audit") == 2
        assert "script" not in str(exports.get_status(EMPLOYEE, job.id))

    asyncio.run(check())


def test_table_over_50_suggests_file_without_fetch_or_charge(monkeypatch: pytest.MonkeyPatch) -> None:
    async def count(*_args):
        return {"count": 51, "columns": ["employee_id", "employee_name", "leave_type", "balance"]}

    async def settings():
        return SETTINGS

    async def audit(*_args):
        return None

    monkeypatch.setattr(exports, "fetch_count", count)
    monkeypatch.setattr(exports, "read_export_settings", settings)
    monkeypatch.setattr(exports, "_audit", audit)
    monkeypatch.setattr(exports, "fetch_rows", lambda *_: (_ for _ in ()).throw(AssertionError("rows read")))
    monkeypatch.setattr(exports, "charge", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("charged")))
    assert asyncio.run(exports.create_job(EMPLOYEE, "leave_balances", {}, "table")) == {
        "status": "too_many_rows", "suggest_file": True, "count": 51,
        "columns": ["employee_id", "employee_name", "leave_type", "balance"],
    }


def test_insufficient_credits_stops_before_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    async def count(*_args):
        events.append("count")
        return {"count": 1, "columns": ["employee_id", "employee_name", "leave_type", "balance"]}

    async def settings():
        return SETTINGS

    async def audit(*_args):
        events.append("audit")

    monkeypatch.setattr(exports, "fetch_count", count)
    monkeypatch.setattr(exports, "read_export_settings", settings)
    monkeypatch.setattr(exports, "check_amount", lambda *_: False)
    monkeypatch.setattr(exports, "_audit", audit)
    monkeypatch.setattr(exports, "fetch_rows", lambda *_: (_ for _ in ()).throw(AssertionError("rows read")))
    with pytest.raises(exports.InsufficientCredits):
        asyncio.run(exports.create_job(EMPLOYEE, "leave_balances", {}, "csv"))
    assert events == ["count", "audit"]


def test_failure_after_charge_refunds(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    job = ExportJob(
        id=exports.uuid4(), user_id=EMPLOYEE.user_id, company_id=EMPLOYEE.company_id, team_id=None, role=Role.EMPLOYEE.value,
        dataset="leave_balances", format="csv", count=1,
        columns=["employee_id", "employee_name", "leave_type", "balance"],
        expires_at=exports.datetime.now(exports.timezone.utc) + exports._TTL,
    )

    async def rows(*_args):
        return [{"employee_id": "employee-a1", "employee_name": "A", "leave_type": "annual", "balance": 8}]

    async def charged(*_args, **_kwargs):
        calls.append("charge")
        return {"id": "debit-1"}

    async def refunded(*_args, **_kwargs):
        calls.append("refund")

    async def audit(_user, _id, _dataset, _format, _result, status, _count):
        calls.append(status)
        if status == "complete":
            raise RuntimeError("audit failed")

    monkeypatch.setattr(exports, "fetch_rows", rows)
    monkeypatch.setattr(exports, "charge", charged)
    monkeypatch.setattr(exports, "refund", refunded)
    monkeypatch.setattr(exports, "_audit", audit)
    asyncio.run(exports._build(job, EMPLOYEE, {}, SETTINGS))
    assert job.status == "failed"
    assert calls == ["charge", "complete", "refund", "failed"]
    assert job.content is None


def test_file_formats_escape_spreadsheet_formulas() -> None:
    job = ExportJob(
        id=exports.uuid4(), user_id=EMPLOYEE.user_id, company_id=EMPLOYEE.company_id, team_id=None, role=Role.EMPLOYEE.value,
        dataset="leave_balances", format="csv", count=1,
        columns=["employee_id", "employee_name", "leave_type", "balance"],
        expires_at=exports.datetime.now(exports.timezone.utc) + exports._TTL,
    )
    rows = [{"employee_id": "employee-a1", "employee_name": "=1+1", "leave_type": "annual", "balance": 8}]
    csv_data, _, _ = exports._render(job, rows)
    assert b"'=1+1" in csv_data

    job.format = "excel"
    excel_data, _, _ = exports._render(job, rows)
    assert excel_data[:2] == b"PK"
    from io import BytesIO
    from openpyxl import load_workbook
    workbook = load_workbook(BytesIO(excel_data))
    assert workbook.active["B2"].value == "'=1+1"

    job.format = "pdf"
    pdf_data, _, _ = exports._render(job, rows)
    assert pdf_data.startswith(b"%PDF")


def test_authenticated_routes_keep_rows_out_of_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(__file__).resolve().parents[1] / "mock_data"
    for name in ("companies.json", "employee_credits.json", "price_list.json"):
        shutil.copy(source / name, tmp_path / name)
    (tmp_path / "credit_ledger.jsonl").touch()
    connector = MockCreditConnector(tmp_path)
    connector.save_employee_balance(EMPLOYEE.user_id, 10)
    monkeypatch.setattr(credit_rules, "get_credit_connector", lambda: connector)

    async def audit(**_kwargs):
        return None

    async def export_audit(*_args):
        return None

    async def count(*_args):
        return {"count": 1, "columns": ["employee_id", "employee_name", "leave_type", "balance"]}

    async def rows(*_args):
        return [{"employee_id": "employee-a1", "employee_name": "Private row",
                 "leave_type": "annual", "balance": 8}]

    async def settings():
        return SETTINGS

    monkeypatch.setattr(credit_rules, "log_event", audit)
    monkeypatch.setattr(audit_middleware, "log_event", audit)
    monkeypatch.setattr(exports, "_audit", export_audit)
    monkeypatch.setattr(exports, "fetch_count", count)
    monkeypatch.setattr(exports, "fetch_rows", rows)
    monkeypatch.setattr(exports, "read_export_settings", settings)
    exports._JOBS.clear()

    active_user = EMPLOYEE

    async def identity(_request: Request) -> Identity:
        return active_user

    agent_app.dependency_overrides[get_current_user] = identity

    async def check() -> None:
        nonlocal active_user
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=agent_app), base_url="http://agent") as client:
            counted = await client.post("/exports/count", json={"dataset": "leave_balances", "filters": {}})
            assert counted.status_code == 200
            assert "Private row" not in counted.text
            started = await client.post("/exports/jobs", json={"dataset": "leave_balances", "filters": {}, "format": "table"})
            assert started.status_code == 200
            assert "Private row" not in started.text
            job_id = exports.UUID(started.json()["job_id"])
            await exports.get_job(EMPLOYEE, job_id).task
            status = await client.get(f"/exports/jobs/{job_id}")
            assert status.json()["status"] == "complete"
            assert "Private row" not in status.text
            content = await client.get(f"/exports/jobs/{job_id}/content")
            assert content.status_code == 200
            assert "Private row" in content.text
            active_user = Identity(user_id="employee-b1", company_id="company-b", role=Role.EMPLOYEE)
            forbidden = await client.get(f"/exports/jobs/{job_id}/content")
            assert forbidden.status_code == 404

    try:
        asyncio.run(check())
    finally:
        agent_app.dependency_overrides.clear()
    assert connector.get_employee_balance(EMPLOYEE.user_id)["balance"] == 8
