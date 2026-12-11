from fastapi.testclient import TestClient

from app.database.session import SessionLocal
from app.main import app
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.reporting import BugReport, EvidenceArtifact
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import get_current_user


def test_cross_user_project_and_module_authorization(client: TestClient) -> None:
    """Verify non-owner QA user receives 403 across all project, legacy, job, run, test-case, and report routes."""
    resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Owner Isolation Project",
            "base_url": "https://example.com",
            "api_base_url": "https://api.example.com",
            "allowed_domains": ["example.com", "api.example.com"],
            "environment_type": "staging",
        },
    )
    assert resp.status_code == 201
    project_id = resp.json()["id"]

    db = SessionLocal()
    try:
        owner = db.query(User).order_by(User.id.asc()).first()
        tc = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="Auth Test Case",
            description="Authorization verification case",
            category="functional",
            severity="medium",
            target_identifier="/",
            structured_definition={
                "test_case_id": "FE-700",
                "start_url": "/",
                "steps": [{"action": "assert_title", "expected_text": "Example"}],
            },
            expected_result="Loads",
            approval_status="pending",
        )
        run = TestRun(
            project_id=project_id,
            module_type="frontend",
            status="completed",
            total_tests=1,
            created_by=owner.id,
        )
        job = BackgroundJob(
            project_id=project_id,
            user_id=owner.id,
            job_type="website_crawl",
            status="queued",
            progress_percent=0,
            current_step="Queued",
            request_payload={},
        )
        db.add_all([tc, run, job])
        db.commit()
        db.refresh(tc)
        db.refresh(run)
        db.refresh(job)

        res = TestResult(
            test_run_id=run.id,
            test_case_id=tc.id,
            status="failed",
            duration_ms=100,
            actual_result="Failed",
        )
        db.add(res)
        db.commit()
        db.refresh(res)

        bug = BugReport(
            project_id=project_id,
            test_result_id=res.id,
            module_type="frontend",
            title="Auth Bug",
            severity="medium",
            route_or_endpoint="/",
            expected_result="OK",
            actual_result="Fail",
            details_json={},
            status="open",
        )
        art = EvidenceArtifact(
            test_result_id=res.id,
            artifact_type="screenshot",
            file_path="screenshots/nonexistent.png",
            mime_type="image/png",
            size_bytes=123,
        )
        db.add_all([bug, art])
        db.commit()
        db.refresh(bug)
        db.refresh(art)
        tc_id, run_id, job_id, bug_id, art_id = tc.id, run.id, job.id, bug.id, art.id
    finally:
        db.close()

    other_user = User(
        id=888888,
        email="intruder@webtester.local",
        hashed_password="!",
        full_name="Intruder QA",
        role="qa",
        is_active=True,
    )

    try:
        app.dependency_overrides[get_current_user] = lambda: other_user

        forbidden_calls = [
            ("GET", f"/api/v1/projects/{project_id}", None),
            ("PATCH", f"/api/v1/projects/{project_id}", {"name": "Hacked"}),
            ("DELETE", f"/api/v1/projects/{project_id}", None),
            ("GET", f"/api/v1/projects/{project_id}/auth-profiles", None),
            ("POST", f"/api/v1/projects/{project_id}/auth-profiles/backend", {"name": "x", "credentials": {"auth_type": "bearer", "token": "t"}}),
            ("GET", f"/api/v1/projects/{project_id}/frontend/pages", None),
            ("POST", f"/api/v1/projects/{project_id}/frontend/discover", {}),
            ("POST", f"/api/v1/projects/{project_id}/frontend/generate-tests", {}),
            ("GET", f"/api/v1/projects/{project_id}/frontend/runs", None),
            ("POST", f"/api/v1/projects/{project_id}/frontend/runs", {"test_case_ids": [tc_id]}),
            ("GET", f"/api/v1/projects/{project_id}/backend/endpoints", None),
            ("POST", f"/api/v1/projects/{project_id}/backend/discover/endpoints", {"endpoints": [{"method": "GET", "path": "/health"}]}),
            ("POST", f"/api/v1/projects/{project_id}/backend/generate-tests", {}),
            ("GET", f"/api/v1/projects/{project_id}/backend/runs", None),
            ("POST", f"/api/v1/projects/{project_id}/backend/runs", {"test_case_ids": [tc_id]}),
            ("GET", f"/api/v1/projects/{project_id}/test-cases", None),
            ("GET", f"/api/v1/test-cases/{tc_id}", None),
            ("PATCH", f"/api/v1/test-cases/{tc_id}", {"title": "Tampered"}),
            ("POST", f"/api/v1/test-cases/{tc_id}/approve", {}),
            ("POST", f"/api/v1/test-cases/{tc_id}/reject", {"reason": "No"}),
            ("POST", f"/api/v1/projects/{project_id}/test-cases/batch-approve", {"test_case_ids": [tc_id]}),
            ("GET", f"/api/v1/runs/{run_id}", None),
            ("GET", f"/api/v1/runs/{run_id}/results", None),
            ("POST", f"/api/v1/runs/{run_id}/cancel", None),
            ("POST", f"/api/v1/projects/{project_id}/runs/combined", {"frontend_test_case_ids": [tc_id]}),
            ("POST", f"/api/v1/projects/{project_id}/jobs/discover", {}),
            ("GET", f"/api/v1/jobs/{job_id}", None),
            ("GET", f"/api/v1/projects/{project_id}/jobs", None),
            ("GET", f"/api/v1/jobs/{job_id}/result", None),
            ("POST", f"/api/v1/jobs/{job_id}/cancel", None),
            ("GET", f"/api/v1/projects/{project_id}/reports", None),
            ("GET", f"/api/v1/reports/{bug_id}", None),
            ("GET", f"/api/v1/runs/{run_id}/report", None),
            ("GET", f"/api/v1/evidence/{art_id}", None),
        ]

        for method, path, body in forbidden_calls:
            if method == "GET":
                r = client.get(path)
            elif method == "POST":
                r = client.post(path, json=body)
            elif method == "PATCH":
                r = client.patch(path, json=body)
            elif method == "DELETE":
                r = client.delete(path)
            else:
                raise AssertionError(method)
            assert r.status_code == 403, f"Expected 403 for {method} {path}, got {r.status_code}: {r.text}"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        client.delete(f"/api/v1/projects/{project_id}")
