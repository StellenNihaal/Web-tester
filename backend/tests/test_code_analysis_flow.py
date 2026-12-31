"""From uploaded code to API tests and bug reports with a suggested fix (requires web_tester_test)."""
import json

import pytest

import app.api.code_analysis as code_api
from app.config import settings
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import BugReport
from app.models.test_case import TestCase
from app.services import code_source
from app.services.report_generator import ReportGeneratorService
from app.workers import jobs_worker
from test_code_analysis import FakeAI, make_zip

ORDERS = (
    "from fastapi import APIRouter, Depends, FastAPI\nfrom pydantic import BaseModel\napp = FastAPI()\n"
    "class Order(BaseModel):\n    sku: str\n    amount: int\n"
    "@app.post('/api/orders')\ndef create_order(order: Order, user=Depends(get_current_user)):\n"
    "    price = PRICES[order.sku]\n    return {'total': price * order.amount}\n"
    "@app.get('/api/orders/{order_id}')\ndef read_order(order_id: int): ...\n"
    "SECRET_KEY = 'a8f5f167f44f4964e6c998dee827110c'\n"
)


@pytest.fixture
def project_id(client, tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(code_api, "publish", lambda db, task, *args, **kwargs: None)  # each test runs the job itself
    queued = []
    monkeypatch.setattr(
        jobs_worker.generate_backend_tests_job_task, "delay", lambda job_id: queued.append(job_id) or type("T", (), {"id": "t"})()
    )
    made = client.post("/api/v1/projects", json={
        "name": "Code analysis", "base_url": "https://shop.example.com", "allowed_domains": ["shop.example.com"], "environment_type": "staging",
    })
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    client.queued = queued
    yield pid
    client.delete(f"/api/v1/projects/{pid}")
    assert not code_source.project_folder(pid).exists()


def analyse(client, pid: int, files: dict[str, str], **options) -> dict:
    up = client.post(f"/api/v1/projects/{pid}/code/upload", content=make_zip(files), headers={"Content-Type": "application/zip"})
    assert up.status_code == 201, up.text
    job = client.post(f"/api/v1/projects/{pid}/jobs/code-analysis", json={"upload_id": up.json()["upload_id"], "source_name": "shop.zip", **options})
    assert job.status_code == 202, job.text
    done = jobs_worker.execute_code_analysis_job_sync(job.json()["id"])
    assert "code_analysis_id" in done, done
    return done


def failed_result(pid: int, *, module: str, target: str, definition: dict, **result) -> tuple[int, int]:
    with SessionLocal() as db:
        owner = db.get(Project, pid).owner_id
        case = TestCase(
            project_id=pid, module_type=module, title="Order something", description="Order it", category="functional", severity="high",
            target_identifier=target, is_destructive=False, structured_definition=definition, expected_result="It is ordered",
            approval_status="approved", version=1, created_by_ai=True,
        )
        run = TestRun(project_id=pid, module_type=module, status="completed", total_tests=1, created_by=owner)
        db.add_all([case, run])
        db.flush()
        db.add(TestResult(test_run_id=run.id, test_case_id=case.id, status="failed", duration_ms=10, **result))
        db.commit()
        [bug] = ReportGeneratorService(db).generate_for_run(run)
        return bug.id, run.id


def order_bug(pid: int) -> tuple[int, int]:
    return failed_result(
        pid, module="backend", target="POST /api/orders", http_status_code=500, error_description="Expected HTTP status in [422], got 500",
        definition={"request": {"method": "POST", "path": "/api/orders"}, "assertions": {"expected_status_codes": [422]}},
    )


def test_code_becomes_a_report_endpoints_and_a_test_job(client, project_id: int) -> None:
    done = analyse(client, project_id, {"shop/main.py": ORDERS, "shop/readme.md": "x"}, generate_tests=True)
    [summary] = client.get(f"/api/v1/projects/{project_id}/code/analyses").json()
    assert (summary["source_name"], summary["files_checked"], summary["endpoint_count"], summary["ai_used"]) == ("shop.zip", 1, 2, False)
    whole = client.get(f"/api/v1/code/analyses/{summary['id']}").json()
    assert whole["results"]["frameworks"] == ["FastAPI"]
    assert [f["rule"] for f in whole["results"]["findings"]] == ["secret_in_code"]
    assert "a8f5f167" not in json.dumps(whole)

    endpoints = client.get(f"/api/v1/projects/{project_id}/backend/endpoints", params={"source": "codebase"}).json()
    assert {(e["method"], e["path"], e["auth_required"]) for e in endpoints} == {("POST", "/api/orders", True), ("GET", "/api/orders/{order_id}", False)}
    assert client.queued == [done["generation_job_id"]]

    folder = code_source.project_folder(project_id)
    assert [p.name for p in folder.iterdir()] == [f"analysis-{summary['id']}.zip"]  # the upload with the secret is gone
    assert "a8f5f167" not in code_source.load_snapshot(project_id, summary["id"])["main.py"]

    assert client.delete(f"/api/v1/code/analyses/{summary['id']}").status_code == 204
    assert list(folder.iterdir()) == []


def test_endpoints_of_an_api_description_are_kept_and_not_doubled(client, project_id: int) -> None:
    client.post(f"/api/v1/projects/{project_id}/backend/discover/endpoints", json={"endpoints": [{"method": "GET", "path": "/api/orders/{id}"}]})
    for _ in range(2):
        analyse(client, project_id, {"main.py": ORDERS})
    endpoints = client.get(f"/api/v1/projects/{project_id}/backend/endpoints").json()
    assert sorted((e["source"], e["method"]) for e in endpoints) == [("codebase", "POST"), ("manual", "GET")]


def test_the_test_writer_sees_code_only_when_the_user_allowed_it(client, project_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.test_generator import TestGeneratorService

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")
    case = {
        "test_case_id": "BE-001", "title": "Refuses an unknown product", "description": "Orders a product that does not exist.",
        "category": "negative", "priority": "P1", "severity": "high", "request": {"method": "POST", "path": "/api/orders", "body": {"sku": "?"}},
        "assertions": {"expected_status_codes": [422]}, "expected_result": "The order is refused",
    }
    for allowed in (False, True):
        analyse(client, project_id, {"main.py": ORDERS}, use_ai=allowed)
        ai = FakeAI({"test_cases": [case]})
        with SessionLocal() as db:
            [test] = TestGeneratorService(db, llm_client=ai, rag_enabled=False).generate_backend_tests(db.get(Project, project_id))
            assert test.approval_status == "pending"  # never runs without approval
        assert ("PRICES[order.sku]" in ai.prompts[0]) is allowed
        assert "a8f5f167" not in ai.prompts[0]


def test_api_bug_gets_a_place_in_the_code_and_a_checked_change(client, project_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    ai = FakeAI({"findings": []})
    monkeypatch.setattr("app.services.code_analyzer.GeminiClient", lambda: ai)
    analyse(client, project_id, {"main.py": ORDERS}, use_ai=True)
    bug_id, run_id = order_bug(project_id)
    fix = client.get(f"/api/v1/reports/{bug_id}").json()["details_json"]["suggested_fix"]
    assert fix["source"] == "rules" and "failed while it handled" in fix["summary"] and fix["change"] is None
    assert [(p["file"], p["line"]) for p in fix["places"]] == [("main.py", 8)]

    good = {"explanation": "Unknown sku.", "suggested_fix": "Refuse it.", "file": "main.py", "original_code": "    price = PRICES[order.sku]",
            "fixed_code": "    price = PRICES.get(order.sku)\n    if price is None:\n        raise HTTPException(422)"}
    for answer, kept in ((good, True), ({**good, "original_code": "price = invented()"}, False), ({**good, "file": "../.env"}, False)):
        ai.answer, ai.prompts = answer, []
        monkeypatch.setattr("app.services.report_generator.GeminiClient", lambda: ai)
        details = client.post(f"/api/v1/reports/{bug_id}/explain").json()["details_json"]
        assert details["ai_assisted_explanation"] == "Unknown sku."
        assert details["suggested_fix"]["summary"] == "Refuse it."
        assert bool(details["suggested_fix"]["change"]) is kept
        assert "PRICES[order.sku]" in ai.prompts[0] and "a8f5f167" not in ai.prompts[0]
        if kept:
            assert details["suggested_fix"]["change"]["line"] == 9
            assert "-    price = PRICES[order.sku]\n+    price = PRICES.get" in details["suggested_fix"]["change"]["diff"]

    assert "**Suggested fix**: Refuse it." in client.get(f"/api/v1/projects/{project_id}/reports/export?format=markdown").text
    for kind in ("pdf", "xlsx", "json"):
        assert client.get(f"/api/v1/projects/{project_id}/reports/export?format={kind}").status_code == 200
    [listed] = client.get(f"/api/v1/runs/{run_id}/report").json()["bugs_and_failures"]["confirmed_bugs"]
    assert (listed["suggested_fix"], listed["code_places"]) == ("Refuse it.", "main.py:8")
    assert client.get(f"/api/v1/runs/{run_id}/report/export?format=pdf").status_code == 200


def test_page_bug_is_traced_by_the_script_error_and_the_failed_request(client, project_id: int) -> None:
    analyse(client, project_id, {
        "main.py": ORDERS, "src/App.tsx": "<Route path=\"/checkout\" element={<Checkout />} />",
        "src/pages/Checkout.tsx": "export function Checkout() {\n  return cart.items.length\n}\n<button id=\"place-order\" />",
    })
    bug_id, _ = failed_result(
        project_id, module="frontend", target="/checkout", error_description="Console errors", http_status_code=None,
        definition={"steps": [{"action": "click", "selector": "#place-order"}]},
        console_errors=[{"message": "TypeError at https://shop.example.com/src/pages/Checkout.tsx?t=1:2:10"}],
        network_errors=[{"url": "https://shop.example.com/api/orders", "method": "POST", "status": 500}],
    )
    places = client.get(f"/api/v1/reports/{bug_id}").json()["details_json"]["suggested_fix"]["places"]
    assert [(p["file"], p["line"]) for p in places] == [
        ("src/pages/Checkout.tsx", 2), ("main.py", 8), ("src/App.tsx", 1), ("src/pages/Checkout.tsx", 4),
    ]


def test_bug_without_analysed_code_still_gets_steps(client, project_id: int) -> None:
    bug_id, _ = order_bug(project_id)
    fix = client.get(f"/api/v1/reports/{bug_id}").json()["details_json"]["suggested_fix"]
    assert fix["steps"] and fix["places"] == []


def test_bad_uploads_and_folders_are_refused(client, project_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    upload, start = f"/api/v1/projects/{project_id}/code/upload", f"/api/v1/projects/{project_id}/jobs/code-analysis"
    assert client.post(upload, content=b"not a zip").status_code == 400
    monkeypatch.setattr(code_api, "MAX_UPLOAD_BYTES", 10)
    assert client.post(upload, content=make_zip({"a.py": "x"})).status_code == 413
    assert list(code_source.project_folder(project_id).iterdir()) == []
    assert client.post(start, json={"folder": "C:/Windows"}).status_code == 400
    assert client.post(start, json={"upload_id": "0" * 32}).status_code == 400
    assert client.post(start, json={"upload_id": "../../x"}).status_code == 422
    assert client.post(start, json={}).status_code == 422


def test_other_users_cannot_reach_the_code(client, project_id: int, signed_in_as) -> None:
    analysis_id = analyse(client, project_id, {"main.py": ORDERS})["code_analysis_id"]
    stranger = signed_in_as("code-stranger@example.com")
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as other:
        for method, path in (
            ("GET", f"/api/v1/projects/{project_id}/code/options"), ("GET", f"/api/v1/projects/{project_id}/code/analyses"),
            ("POST", f"/api/v1/projects/{project_id}/code/upload"), ("GET", f"/api/v1/code/analyses/{analysis_id}"),
            ("DELETE", f"/api/v1/code/analyses/{analysis_id}"),
        ):
            assert other.request(method, path, headers=stranger).status_code == 403, path
            assert other.request(method, path).status_code == 401, path


def test_a_cancelled_analysis_saves_nothing(client, project_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs_worker, "_is_job_cancelled", lambda job_id: True)
    up = client.post(f"/api/v1/projects/{project_id}/code/upload", content=make_zip({"main.py": ORDERS})).json()
    job = client.post(f"/api/v1/projects/{project_id}/jobs/code-analysis", json={"upload_id": up["upload_id"]}).json()
    assert jobs_worker.execute_code_analysis_job_sync(job["id"])["status"] == "cancelled"
    assert client.get(f"/api/v1/projects/{project_id}/code/analyses").json() == []
    assert client.get(f"/api/v1/projects/{project_id}/backend/endpoints").json() == []


def test_stored_bug_details_hold_no_link_to_a_deleted_analysis(client, project_id: int) -> None:
    analysis_id = analyse(client, project_id, {"main.py": ORDERS})["code_analysis_id"]
    bug_id, _ = order_bug(project_id)
    client.delete(f"/api/v1/code/analyses/{analysis_id}")
    with SessionLocal() as db:
        assert db.get(BugReport, bug_id).details_json["suggested_fix"]["places"]
    assert client.get(f"/api/v1/reports/{bug_id}").status_code == 200
