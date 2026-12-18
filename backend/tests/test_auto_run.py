"""New tests that run by themselves when the project's owner switched it on."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.reporting import AuditLog
from app.models.test_case import TestCase
from app.services.auto_run import MAX_AUTO_RUN, choose_tests_to_run
from app.workers import jobs_worker


def _case(project_id: int, title: str, category: str, priority: str, severity: str, steps: list[dict], *,
          destructive: bool = False, case_id: int | None = None) -> TestCase:
    return TestCase(
        id=case_id,
        project_id=project_id,
        module_type="frontend",
        title=title,
        description="d" * 10,
        category=category,
        severity=severity,
        target_identifier="/",
        is_destructive=destructive,
        structured_definition={"schema_version": "1.0", "test_case_id": title[:8], "priority": priority,
                               "preconditions": [], "start_url": "/", "steps": steps},
        expected_result="ok",
        approval_status="pending",
        version=1,
        created_by_ai=True,
    )


OPEN = [{"action": "navigate", "url": "/staff"}, {"action": "assert_visible", "selector": "body"}]
FORM = [{"action": "navigate", "url": "/staff/create"}, {"action": "fill", "selector": "#name", "value": ""},
        {"action": "click", "selector": "#save"}, {"action": "assert_url", "url": "/staff/create"}]
FILTER = [{"action": "navigate", "url": "/staff"}, {"action": "select", "selector": "#role", "value": "Admin"},
          {"action": "assert_value", "selector": "#role", "value": "Admin"}]


def test_the_most_critical_and_data_changing_tests_are_chosen() -> None:
    rejects = _case(1, "Reject empty name", "form_validation", "P1", "high", FORM, case_id=1)
    filters = _case(1, "Filter staff by role", "ui_interaction", "P1", "medium", FILTER, case_id=2)
    opens = _case(1, "Page opens: /roles", "navigation", "P2", "low", OPEN, case_id=3)
    edits = _case(1, "Edit and restore a setting", "ui_interaction", "P1", "medium", FORM, destructive=True, case_id=4)
    deletes = _case(1, "Delete staff", "ui_interaction", "P0", "critical", FORM, destructive=True, case_id=5)
    creates = _case(1, "Create staff", "form_validation", "P1", "high", FORM, destructive=True, case_id=6)

    every = [opens, deletes, filters, edits, rejects, creates]
    # Critical first; at the same severity the data-changing one first. Medium filters and low checks wait.
    assert [tc.id for tc in choose_tests_to_run(every)] == [5, 6, 1, 4]
    # On production nothing that changes data runs.
    assert [tc.id for tc in choose_tests_to_run(every, production=True)] == [1]

    many = [_case(1, f"Reject {n}", "form_validation", "P1", "high", FORM, case_id=100 + n) for n in range(30)]
    assert len(choose_tests_to_run(many)) == MAX_AUTO_RUN


def test_new_tests_run_by_themselves_only_when_switched_on(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)
    queued: list[tuple] = []
    monkeypatch.setattr(
        jobs_worker.run_frontend_tests_job_task, "delay", lambda *a: queued.append(a) or SimpleNamespace(id="t-1")
    )
    res = client.post(
        "/api/v1/projects",
        json={"name": "Auto Run Project", "base_url": "https://app.example.com", "allowed_domains": ["app.example.com"]},
    )
    assert res.status_code == 201
    project_id = res.json()["id"]
    assert res.json()["auto_run_new_tests"] is False
    try:
        with SessionLocal() as db:
            cases = [
                _case(project_id, "[FE-1] Page opens: /roles", "navigation", "P2", "low", OPEN),
                _case(project_id, "[FE-2] Reject empty name", "form_validation", "P1", "high", FORM),
                _case(project_id, "[FE-3] Delete staff", "ui_interaction", "P0", "critical", FORM, destructive=True),
                _case(project_id, "[FE-4] Filter staff by role", "ui_interaction", "P1", "medium", FILTER),
            ]
            db.add_all(cases)
            project = db.get(Project, project_id)
            job = BackgroundJob(project_id=project_id, user_id=project.owner_id, job_type="frontend_test_generation",
                                status="running", progress_percent=50, current_step="Writing")
            db.add(job)
            db.commit()
            ids = [c.id for c in cases]
            job_id = job.id

            # Switched off (the default): nothing runs, every test waits for a click.
            assert jobs_worker._auto_run_new_tests(db, project, job, cases, "frontend") == ({}, "")
            assert queued == []

        res = client.patch(f"/api/v1/projects/{project_id}", json={"auto_run_new_tests": True})
        assert res.status_code == 200 and res.json()["auto_run_new_tests"] is True

        with SessionLocal() as db:
            assert db.query(AuditLog).filter(AuditLog.project_id == project_id,
                                             AuditLog.action == "project.auto_run_new_tests").count() == 1
            project = db.get(Project, project_id)
            job = db.get(BackgroundJob, job_id)
            cases = [db.get(TestCase, i) for i in ids]
            ref, said = jobs_worker._auto_run_new_tests(db, project, job, cases, "frontend")
            started = ref["auto_run"]
            assert started["test_count"] == 2 and started["changes_data"] == 1
            assert said == ". 2 critical or data-changing test(s) started by themselves"

            (args,) = queued
            assert args[2] == [ids[2], ids[1]]  # the critical one that deletes, then the high one
            assert args[3] is True  # the switch confirmed the data-changing one
            run = db.get(TestRun, started["run_id"])
            assert run.total_tests == 2 and run.viewport_width == 1920
            run_job = db.get(BackgroundJob, started["job_id"])
            assert run_job.job_type == "frontend_execution" and run_job.request_payload["started_by"] == "auto_run_new_tests"
            run_job_id = run_job.id
            db.expire_all()
            status = {tc.id: db.get(TestCase, tc.id).approval_status for tc in cases}
            assert status == {ids[0]: "pending", ids[1]: "approved", ids[2]: "approved", ids[3]: "pending"}

        # The screen learns which tests are running, so it can mark them and block a second start.
        active = {j["id"]: j for j in client.get("/api/v1/jobs/active").json()}
        assert active[run_job_id]["test_case_ids"] == [ids[2], ids[1]]
        assert active[job_id]["test_case_ids"] == []  # a writing job runs no tests
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
