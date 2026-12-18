import csv
import io
from datetime import timedelta

from fastapi.testclient import TestClient

from app.database.base import utc_now
from app.database.session import SessionLocal
from app.main import app
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import EvidenceArtifact
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import get_current_user


def _create_project_and_cases(client: TestClient) -> tuple[int, list[int]]:
    resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Execution Report Suite",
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
        user = db.query(User).order_by(User.id.asc()).first()
        tc1 = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="Login page loads",
            description="Verify login route renders",
            category="navigation",
            severity="high",
            target_identifier="/login",
            is_destructive=False,
            structured_definition={
                "test_case_id": "FE-101",
                "priority": "P0",
                "preconditions": ["Browser open"],
                "steps": [{"action": "navigate", "url": "/login"}],
            },
            expected_result="Login form visible",
            approval_status="approved",
            version=1,
            approved_by=user.id,
            approved_at=utc_now(),
        )
        tc2 = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="Submit login form",
            description="Verify login submission",
            category="authentication",
            severity="critical",
            target_identifier="/login",
            is_destructive=False,
            structured_definition={
                "test_case_id": "FE-102",
                "priority": "P0",
                "preconditions": ["Valid credentials"],
                "steps": [
                    {"action": "fill", "selector": "#password", "value": "SuperSecret123!"},
                    {"action": "click", "selector": "#submit"},
                ],
            },
            expected_result="Redirects to dashboard",
            approval_status="approved",
            version=1,
            approved_by=user.id,
            approved_at=utc_now(),
        )
        db.add_all([tc1, tc2])
        db.commit()
        db.refresh(tc1)
        db.refresh(tc2)
        return project_id, [tc1.id, tc2.id]
    finally:
        db.close()


def test_execution_report_generation_filtering_redaction_and_exports(client: TestClient) -> None:
    project_id, [tc1_id, tc2_id] = _create_project_and_cases(client)

    try:
        db = SessionLocal()
        try:
            user = db.query(User).order_by(User.id.asc()).first()
            now = utc_now()
            run = TestRun(
                project_id=project_id,
                module_type="frontend",
                browser="chromium",
                viewport_width=1920,
                viewport_height=1080,
                status="completed",
                total_tests=2,
                passed_tests=1,
                failed_tests=1,
                error_tests=0,
                started_at=now,
                finished_at=now,
                created_by=user.id,
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            run_id = run.id

            r1 = TestResult(
                test_run_id=run_id,
                test_case_id=tc1_id,
                status="passed",
                duration_ms=420,
                actual_result="Login form visible",
            )
            r2 = TestResult(
                test_run_id=run_id,
                test_case_id=tc2_id,
                status="failed",
                duration_ms=880,
                actual_result="500 Internal Server Error",
                error_description="Expected redirect, got HTTP 500",
                console_errors=["Auth failed with Bearer secret-jwt-token-xyz"],
                network_errors=[{"url": "/api/login", "status": 500, "authorization": "Bearer abc"}],
                redacted_request={"headers": {"Authorization": "Bearer secret"}, "password": "pw"},
                response_snapshot={"status": 500, "token": "raw-token"},
            )
            db.add_all([r1, r2])
            db.commit()
            db.refresh(r2)

            art = EvidenceArtifact(
                test_result_id=r2.id,
                artifact_type="video",
                file_path=f"recordings/run_{run_id}_result_{r2.id}.webm",
                mime_type="video/webm",
                size_bytes=12345,
            )
            db.add(art)
            db.commit()
        finally:
            db.close()

        # Generate report (POST) and verify idempotency (second POST does not duplicate bugs)
        gen1 = client.post(f"/api/v1/runs/{run_id}/report")
        assert gen1.status_code == 200
        gen2 = client.post(f"/api/v1/runs/{run_id}/report")
        assert gen2.status_code == 200

        data = gen2.json()
        assert data["summary"]["execution_id"] == run_id
        assert data["summary"]["project_name"] == "Execution Report Suite"
        assert data["summary"]["execution_type"] == "frontend"
        assert data["summary"]["overall_status"] == "completed"

        stats = data["statistics"]
        assert stats["total_test_cases"] == 2
        assert stats["passed_tests"] == 1
        assert stats["failed_tests"] == 1
        assert stats["pass_percentage"] == 50.0
        assert stats["failure_percentage"] == 50.0

        # Redaction checks
        failed_case = [c for c in data["test_case_results"] if c["execution_status"] == "failed"][0]
        assert failed_case["priority"] == "P0"
        assert failed_case["evidence"]["videos"][0]["download_url"].startswith("/api/v1/evidence/")
        assert "secret-jwt-token-xyz" not in str(failed_case["evidence"]["console_logs"])
        assert failed_case["evidence"]["network_errors"][0]["authorization"] == "[REDACTED]"
        assert failed_case["evidence"]["api_request"]["password"] == "[REDACTED]"
        assert failed_case["evidence"]["api_response"]["token"] == "[REDACTED]"

        # Confirmed bugs (1, not duplicated across two POST calls)
        assert len(data["bugs_and_failures"]["confirmed_bugs"]) == 1
        assert len(data["bugs_and_failures"]["failed_test_cases"]) == 1

        # GET by execution ID & filtered results
        get_rep = client.get(f"/api/v1/runs/{run_id}/report")
        assert get_rep.status_code == 200
        only_failed = client.get(f"/api/v1/runs/{run_id}/report/results?status=failed")
        assert only_failed.status_code == 200
        assert len(only_failed.json()) == 1

        # List by project with filters
        listed = client.get(
            f"/api/v1/projects/{project_id}/execution-reports?status=completed&execution_type=frontend"
        )
        assert listed.status_code == 200
        assert len(listed.json()) == 1
        assert listed.json()[0]["execution_id"] == run_id

        # PDF Export
        pdf_resp = client.get(f"/api/v1/runs/{run_id}/report/export?format=pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"].startswith("application/pdf")
        assert pdf_resp.content.startswith(b"%PDF-")

        # CSV Export
        csv_resp = client.get(f"/api/v1/runs/{run_id}/report/export?format=csv")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert len(rows) == 3  # header + 2 test cases
        assert rows[0][0] == "Execution ID"
        assert rows[1][6] == str(tc1_id)
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_partial_empty_404_and_unauthorized_execution_reports(client: TestClient) -> None:
    project_id, [tc1_id, tc2_id] = _create_project_and_cases(client)

    try:
        db = SessionLocal()
        try:
            user = db.query(User).order_by(User.id.asc()).first()

            # Partially completed run: planned 3, 1 passed + 1 blocked(error) before cancellation
            partial_run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="cancelled",
                total_tests=3,
                passed_tests=1,
                failed_tests=0,
                error_tests=1,
                created_by=user.id,
            )
            # Empty run: 0 results
            empty_run = TestRun(
                project_id=project_id,
                module_type="backend",
                status="queued",
                total_tests=0,
                created_by=user.id,
            )
            db.add_all([partial_run, empty_run])
            db.commit()
            db.refresh(partial_run)
            db.refresh(empty_run)
            partial_id = partial_run.id
            empty_id = empty_run.id

            db.add_all(
                [
                    TestResult(
                        test_run_id=partial_id,
                        test_case_id=tc1_id,
                        status="passed",
                        duration_ms=250,
                        actual_result="OK",
                    ),
                    TestResult(
                        test_run_id=partial_id,
                        test_case_id=tc2_id,
                        status="error",
                        duration_ms=15000,
                        actual_result="Execution error: Timeout",
                        error_description="Page.goto timeout",
                    ),
                ]
            )
            db.commit()
        finally:
            db.close()

        # Partial run check: navigation timeout is classified as BLOCKED (not a confirmed bug or suspected failure)
        partial_resp = client.get(f"/api/v1/runs/{partial_id}/report")
        assert partial_resp.status_code == 200
        pdata = partial_resp.json()
        assert pdata["summary"]["overall_status"] == "partially_completed"
        assert pdata["statistics"]["blocked_tests"] == 1
        assert pdata["statistics"]["inconclusive_tests"] == 1
        assert len(pdata["bugs_and_failures"]["confirmed_bugs"]) == 0
        assert len(pdata["bugs_and_failures"]["suspected_failures"]) == 0
        assert len(pdata["bugs_and_failures"]["failed_test_cases"]) == 1
        assert pdata["bugs_and_failures"]["failed_test_cases"][0]["failure_category"] == "BLOCKED"

        # Empty run check: 0 results, 0% percentages, valid CSV/PDF exports
        empty_resp = client.get(f"/api/v1/runs/{empty_id}/report")
        assert empty_resp.status_code == 200
        edata = empty_resp.json()
        assert edata["statistics"]["total_test_cases"] == 0
        assert edata["statistics"]["pass_percentage"] == 0.0
        assert edata["test_case_results"] == []
        assert client.get(f"/api/v1/runs/{empty_id}/report/export?format=pdf").status_code == 200
        assert client.get(f"/api/v1/runs/{empty_id}/report/export?format=csv").status_code == 200

        # Non-existent execution ID -> 404
        assert client.get("/api/v1/runs/99999999/report").status_code == 404
        assert client.post("/api/v1/runs/99999999/report").status_code == 404
        assert client.get("/api/v1/runs/99999999/report/export?format=pdf").status_code == 404

        # Unauthorized access -> 403 for non-owner QA user
        other_user = User(
            id=99999,
            email="unauthorized@webtester.local",
            hashed_password="!",
            full_name="Other QA",
            role="qa",
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: other_user
        try:
            assert client.get(f"/api/v1/runs/{partial_id}/report").status_code == 403
            assert client.post(f"/api/v1/runs/{partial_id}/report").status_code == 403
            assert client.get(f"/api/v1/runs/{partial_id}/report/export?format=csv").status_code == 403
            assert client.get(f"/api/v1/projects/{project_id}/execution-reports").status_code == 403
        finally:
            app.dependency_overrides.pop(get_current_user, None)
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_report_classification_timing_and_multipage_pdf(client: TestClient) -> None:
    """Verify failure classification, separate timing metrics, untruncated errors, and multi-page PDF."""
    project_id, [tc1_id, tc2_id] = _create_project_and_cases(client)
    long_error = (
        "Page.goto: Timeout 15000ms exceeded. Call log: - navigating to "
        "\"http://qwaiting.com/\", waiting until \"domcontentloaded\" " + ("x" * 160)
    )

    try:
        db = SessionLocal()
        try:
            user = db.query(User).order_by(User.id.asc()).first()
            base_time = utc_now()

            # 1. All tests passed + explicit timing breakdown
            passed_run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="completed",
                total_tests=2,
                passed_tests=2,
                created_at=base_time,
                started_at=base_time + timedelta(seconds=3),
                finished_at=base_time + timedelta(seconds=10),
                created_by=user.id,
            )
            # 2. All tests blocked (navigation timeouts must NEVER become confirmed bugs)
            blocked_run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="completed",
                total_tests=2,
                error_tests=2,
                created_at=base_time,
                started_at=base_time + timedelta(seconds=2),
                finished_at=base_time + timedelta(seconds=35),
                created_by=user.id,
            )
            # 3. Mixed results + infrastructure error + many cases for multi-page PDF
            mixed_run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="completed",
                total_tests=4,
                passed_tests=1,
                failed_tests=1,
                error_tests=1,
                created_at=base_time,
                started_at=base_time + timedelta(seconds=1),
                finished_at=base_time + timedelta(seconds=11),
                created_by=user.id,
            )
            db.add_all([passed_run, blocked_run, mixed_run])
            db.commit()
            for r in (passed_run, blocked_run, mixed_run):
                db.refresh(r)

            db.add_all(
                [
                    # Passed run
                    TestResult(
                        test_run_id=passed_run.id,
                        test_case_id=tc1_id,
                        status="passed",
                        duration_ms=1200,
                        actual_result="OK",
                    ),
                    TestResult(
                        test_run_id=passed_run.id,
                        test_case_id=tc2_id,
                        status="passed",
                        duration_ms=1800,
                        actual_result="OK",
                    ),
                    # Blocked run (2 navigation timeouts)
                    TestResult(
                        test_run_id=blocked_run.id,
                        test_case_id=tc1_id,
                        status="error",
                        duration_ms=15050,
                        actual_result="Execution error: Timeout",
                        error_description=long_error,
                    ),
                    TestResult(
                        test_run_id=blocked_run.id,
                        test_case_id=tc2_id,
                        status="error",
                        duration_ms=15050,
                        actual_result="Execution error: Timeout",
                        error_description="Locator.click: Timeout 15000ms exceeded waiting for #submit",
                    ),
                    # Mixed run: passed + failed (suspected until POST /report) + infra error + skipped
                    TestResult(
                        test_run_id=mixed_run.id,
                        test_case_id=tc1_id,
                        status="passed",
                        duration_ms=500,
                        actual_result="Passed",
                    ),
                    TestResult(
                        test_run_id=mixed_run.id,
                        test_case_id=tc2_id,
                        status="failed",
                        duration_ms=900,
                        actual_result="AssertionError: expected Welcome",
                        error_description="AssertionError: expected Welcome, got 404",
                    ),
                    TestResult(
                        test_run_id=mixed_run.id,
                        test_case_id=tc1_id,
                        status="error",
                        duration_ms=300,
                        actual_result="Worker crash",
                        error_description="Target page, context or browser has been closed",
                    ),
                    TestResult(
                        test_run_id=mixed_run.id,
                        test_case_id=tc2_id,
                        status="skipped",
                        duration_ms=0,
                        actual_result="Skipped due to precondition",
                    ),
                ]
            )
            db.commit()
            passed_id = passed_run.id
            blocked_id = blocked_run.id
            mixed_id = mixed_run.id
        finally:
            db.close()

        # 1. Verify all-passed + timing breakdown
        p_resp = client.get(f"/api/v1/runs/{passed_id}/report")
        assert p_resp.status_code == 200
        p_data = p_resp.json()
        assert p_data["statistics"]["passed_tests"] == 2
        assert p_data["statistics"]["pass_percentage"] == 100.0
        assert p_data["statistics"]["confirmed_bugs"] == 0
        assert p_data["summary"]["timing"]["queue_wait_ms"] == 3000
        assert p_data["summary"]["timing"]["overall_execution_duration_ms"] == 7000
        assert p_data["summary"]["timing"]["sum_test_durations_ms"] == 3000
        assert p_data["summary"]["timing"]["browser_and_overhead_ms"] == 4000
        assert p_data["test_case_results"][0]["failure_category"] == "PASSED"

        # 2. Verify all-blocked even after POST /report -> 0 confirmed bugs, 2 blocked
        b_resp = client.post(f"/api/v1/runs/{blocked_id}/report")
        assert b_resp.status_code == 200
        b_data = b_resp.json()
        assert b_data["statistics"]["blocked_tests"] == 2
        assert b_data["statistics"]["confirmed_bugs"] == 0
        assert b_data["statistics"]["suspected_failures"] == 0
        assert len(b_data["bugs_and_failures"]["confirmed_bugs"]) == 0
        assert b_data["test_case_results"][0]["failure_category"] == "BLOCKED"
        assert b_data["test_case_results"][0]["relevant_action"] == "Page.goto"
        assert b_data["test_case_results"][0]["error_message"] == long_error
        assert b_data["test_case_results"][1]["relevant_action"] == "Locator.click"

        # 3. Verify mixed results: before POST -> 1 suspected failure, 1 infra error, 1 skipped, 1 passed
        m_get = client.get(f"/api/v1/runs/{mixed_id}/report")
        assert m_get.status_code == 200
        m_before = m_get.json()
        assert m_before["statistics"]["passed_tests"] == 1
        assert m_before["statistics"]["failed_tests"] == 1
        assert m_before["statistics"]["infrastructure_errors"] == 1
        assert m_before["statistics"]["skipped_tests"] == 1
        assert m_before["statistics"]["suspected_failures"] == 1
        assert m_before["statistics"]["confirmed_bugs"] == 0
        categories = [item["failure_category"] for item in m_before["test_case_results"]]
        assert categories == ["PASSED", "SUSPECTED_FAILURE", "INFRASTRUCTURE_ERROR", "SKIPPED"]

        # POST /report records the failed test as a possible bug: nothing proves that the website is at fault
        m_post = client.post(f"/api/v1/runs/{mixed_id}/report")
        assert m_post.status_code == 200
        assert m_post.json()["statistics"]["confirmed_bugs"] == 0
        assert m_post.json()["statistics"]["suspected_failures"] == 1

        # A person who looked at it confirms it; the infra error stays INFRASTRUCTURE_ERROR
        failed_id = next(
            i["test_result_id"] for i in m_before["test_case_results"] if i["failure_category"] == "SUSPECTED_FAILURE"
        )
        (bug,) = [
            b for b in client.get(f"/api/v1/projects/{m_before['summary']['project_id']}/reports").json()
            if b["test_result_id"] == failed_id
        ]
        assert bug["confirmation"] is None
        confirmed = client.patch(f"/api/v1/reports/{bug['id']}", json={"status": "acknowledged"}).json()
        assert confirmed["confirmation"] == "Confirmed by a person."
        m_after = client.get(f"/api/v1/runs/{mixed_id}/report").json()
        assert m_after["statistics"]["confirmed_bugs"] == 1
        assert m_after["statistics"]["suspected_failures"] == 0
        assert m_after["statistics"]["infrastructure_errors"] == 1

        # Verify PDF export succeeds and is non-empty
        pdf_resp = client.get(f"/api/v1/runs/{blocked_id}/report/export?format=pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.content.startswith(b"%PDF-")
        assert len(pdf_resp.content) > 1500
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_reporting_integrity_preserves_evidence_and_excludes_infra_bugs(client: TestClient) -> None:
    """Verify reports preserve original_exception, status, request/response, artifacts,
    console/network errors, and never classify infrastructure errors as confirmed bugs."""
    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "Reporting Integrity Project",
            "base_url": "https://example.com",
            "allowed_domains": ["example.com"],
        },
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    try:
        db = SessionLocal()
        try:
            owner = db.query(User).order_by(User.id.asc()).first()
            tc = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="Checkout Submit Integrity",
                description="Verify checkout evidence preservation",
                category="functional",
                severity="high",
                target_identifier="/checkout",
                structured_definition={
                    "test_case_id": "FE-901",
                    "priority": "P0",
                    "start_url": "/checkout",
                    "steps": [{"action": "click", "selector": "#pay"}],
                },
                expected_result="Order confirmed",
                approval_status="approved",
                version=1,
            )
            db.add(tc)
            db.commit()
            db.refresh(tc)

            run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="completed",
                total_tests=1,
                failed_tests=0,
                error_tests=1,
                created_by=owner.id,
                started_at=utc_now() - timedelta(seconds=5),
                finished_at=utc_now(),
            )
            db.add(run)
            db.commit()
            db.refresh(run)

            res = TestResult(
                test_run_id=run.id,
                test_case_id=tc.id,
                status="failed",
                duration_ms=1200,
                actual_result="Browser disconnected unexpectedly",
                error_description="Target page, context or browser has been closed",
                console_errors=["Uncaught TypeError: window.pay is not a function"],
                network_errors=[{"url": "https://example.com/api/pay", "status": 502}],
                redacted_request={"method": "POST", "url": "https://example.com/api/pay", "headers": {"authorization": "[REDACTED]"}},
                response_snapshot={
                    "original_exception": "TargetClosedError",
                    "error_code": "browser_infrastructure_failure",
                    "failure_category": "INFRASTRUCTURE_ERROR",
                    "status_code": 502,
                },
            )
            db.add(res)
            db.commit()
            db.refresh(res)

            shot = EvidenceArtifact(test_result_id=res.id, artifact_type="screenshot", file_path="screenshots/s1.png", mime_type="image/png", size_bytes=100)
            vid = EvidenceArtifact(test_result_id=res.id, artifact_type="video", file_path="videos/v1.webm", mime_type="video/webm", size_bytes=200)
            trc = EvidenceArtifact(test_result_id=res.id, artifact_type="trace", file_path="traces/t1.zip", mime_type="application/zip", size_bytes=300)
            db.add_all([shot, vid, trc])
            db.commit()
            run_id = run.id
        finally:
            db.close()

        # Generate report and confirm infrastructure error is NOT turned into a confirmed bug
        rep_resp = client.post(f"/api/v1/runs/{run_id}/report")
        assert rep_resp.status_code == 200
        rep = rep_resp.json()

        assert rep["statistics"]["confirmed_bugs"] == 0
        assert rep["statistics"]["infrastructure_errors"] == 1
        assert len(rep["bugs_and_failures"]["confirmed_bugs"]) == 0

        item = rep["test_case_results"][0]
        assert item["original_exception"] == "TargetClosedError"
        assert item["failure_category"] == "INFRASTRUCTURE_ERROR"
        assert item["error_message"] == "Target page, context or browser has been closed"
        assert len(item["screenshot_references"]) == 1
        assert item["video_reference"] is not None
        assert item["trace_reference"] is not None
        assert item["evidence"]["console_logs"] == ["Uncaught TypeError: window.pay is not a function"]
        assert item["evidence"]["network_errors"] == [{"url": "https://example.com/api/pay", "status": 502}]
        assert item["evidence"]["api_request"]["headers"]["authorization"] == "[REDACTED]"
        assert item["evidence"]["api_response"]["status_code"] == 502
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_js_error_details_api_correlation_and_evidence_based_confirmation(client: TestClient) -> None:
    """Verify JS stack/location capture, API correlation, and evidence-based classification:
    - Uncorroborated JS error with passing steps -> INCONCLUSIVE (not CONFIRMED_BUG)
    - JS error with correlated failed API -> CONFIRMED_BUG
    - Invalid test config -> TEST_DEFINITION_ERROR
    """
    from app.automation.telemetry import (
        TelemetryCollector,
        correlate_js_errors_with_api_requests,
        evaluate_js_error_impact,
    )

    # 1. Unit test stack parsing + API correlation + impact evaluation
    col = TelemetryCollector(allowed_domains=["qwaiting.com"], test_case_id=101)
    col.record_console(
        "Cannot read properties of undefined (reading 'data')",
        page_url="https://qwaiting.com/signup",
        stack="TypeError: Cannot read properties of undefined (reading 'data')\n    at submitForm (https://qwaiting.com/assets/signup.js:42:17)",
        is_pageerror=True,
    )
    assert len(col.console_errors) == 1
    js_entry = col.console_errors[0]
    assert js_entry["source"] == "first_party"
    assert js_entry["source_file"] == "https://qwaiting.com/assets/signup.js"
    assert js_entry["line_number"] == 42
    assert js_entry["column_number"] == 17
    assert "submitForm" in js_entry["stack"]

    # Without API requests -> correlated_api_requests is omitted (never fabricated)
    correlate_js_errors_with_api_requests(col.console_errors, [], [], [])
    assert "correlated_api_requests" not in col.console_errors[0]
    impact_no_api = evaluate_js_error_impact(
        col.console_errors, [], steps_succeeded=True, has_functional_failure=False
    )
    assert impact_no_api["classification"] == "INCONCLUSIVE"
    assert impact_no_api["confidence"] == "low"

    # With a failed xhr request -> correlated and CONFIRMED_BUG
    col.console_errors[0]["_ts"] = 100.0
    correlate_js_errors_with_api_requests(
        col.console_errors,
        [{"method": "POST", "url": "https://qwaiting.com/api/signup", "resource_type": "xhr", "timestamp": "t", "_ts": 99.5}],
        [{"url": "https://qwaiting.com/api/signup", "status": 500, "content_type": "application/json", "timestamp": "t"}],
        [{"url": "https://qwaiting.com/api/signup", "status": 500, "resource_type": "xhr", "source": "first_party", "attribution": "FIRST_PARTY", "relevance": "relevant_http_error"}],
        allowed_domains=["qwaiting.com"],
    )
    assert len(col.console_errors[0]["correlated_api_requests"]) == 1
    assert col.console_errors[0]["correlated_api_requests"][0]["status"] == 500
    impact_with_api = evaluate_js_error_impact(
        col.console_errors, col.network_errors, steps_succeeded=True, has_functional_failure=False
    )
    assert impact_with_api["classification"] == "CONFIRMED_BUG"
    assert impact_with_api["confidence"] == "high"

    # 2. Integration test through ReportGeneratorService: INCONCLUSIVE vs CONFIRMED_BUG vs TEST_DEFINITION_ERROR
    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "Evidence Classification Project",
            "base_url": "https://qwaiting.com",
            "allowed_domains": ["qwaiting.com"],
        },
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    try:
        db = SessionLocal()
        try:
            owner = db.query(User).order_by(User.id.asc()).first()
            tc_inconclusive = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-002] Signup Console Error Without Functional Impact",
                description="Verify signup page",
                category="functional",
                severity="high",
                target_identifier="/signup",
                structured_definition={"test_case_id": "FE-002", "priority": "P0", "start_url": "/signup", "steps": []},
                expected_result="Loads cleanly",
                approval_status="approved",
                version=1,
            )
            tc_confirmed = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-004] Cloud Software With Correlated 500",
                description="Verify cloud software page",
                category="functional",
                severity="high",
                target_identifier="/products/cloud-based-software",
                structured_definition={"test_case_id": "FE-004", "priority": "P1", "start_url": "/products/cloud-based-software", "steps": []},
                expected_result="Loads without 500",
                approval_status="approved",
                version=1,
            )
            tc_def_err = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-005] Invalid Test Action",
                description="Bad test definition",
                category="functional",
                severity="low",
                target_identifier="/",
                structured_definition={"test_case_id": "FE-005", "priority": "P2", "start_url": "/", "steps": []},
                expected_result="Valid step",
                approval_status="approved",
                version=1,
            )
            db.add_all([tc_inconclusive, tc_confirmed, tc_def_err])
            db.commit()
            for t in (tc_inconclusive, tc_confirmed, tc_def_err):
                db.refresh(t)

            run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="completed",
                total_tests=3,
                passed_tests=0,
                failed_tests=2,
                error_tests=1,
                created_by=owner.id,
            )
            db.add(run)
            db.commit()
            db.refresh(run)

            r_inc = TestResult(
                test_run_id=run.id,
                test_case_id=tc_inconclusive.id,
                status="failed",
                duration_ms=5000,
                actual_result="Console errors detected",
                error_description="Console errors detected: Cannot read properties of undefined (reading 'data')",
                console_errors=[col.console_errors[0]],
                response_snapshot={
                    "error_code": "application_javascript_error",
                    "failure_category": "INCONCLUSIVE",
                    "js_impact": impact_no_api,
                },
            )
            r_conf = TestResult(
                test_run_id=run.id,
                test_case_id=tc_confirmed.id,
                status="failed",
                duration_ms=4000,
                actual_result="Console errors + 500 API detected",
                error_description="Console errors detected with correlated HTTP 500",
                console_errors=[col.console_errors[0]],
                network_errors=col.network_errors,
                response_snapshot={
                    "error_code": "application_javascript_error",
                    "failure_category": "CONFIRMED_BUG",
                    "js_impact": impact_with_api,
                },
            )
            r_def = TestResult(
                test_run_id=run.id,
                test_case_id=tc_def_err.id,
                status="error",
                duration_ms=100,
                actual_result="Execution error: Unsupported action",
                error_description="Unsupported action 'bad_action'",
                response_snapshot={
                    "error_code": "test_definition_error",
                    "failure_category": "BLOCKED",
                },
            )
            db.add_all([r_inc, r_conf, r_def])
            db.commit()
            run_id = run.id
            inc_id, conf_id, def_id = tc_inconclusive.id, tc_confirmed.id, tc_def_err.id
        finally:
            db.close()

        rep_resp = client.post(f"/api/v1/runs/{run_id}/report")
        assert rep_resp.status_code == 200
        rep = rep_resp.json()

        assert rep["statistics"]["confirmed_bugs"] == 1
        assert rep["statistics"]["inconclusive_tests"] == 1
        by_tc = {item["test_case_id"]: item for item in rep["test_case_results"]}
        assert by_tc[inc_id]["failure_category"] == "INCONCLUSIVE"
        assert by_tc[inc_id]["confidence"] == "low"
        assert by_tc[inc_id]["reproduction_count"] == 1
        assert by_tc[conf_id]["failure_category"] == "CONFIRMED_BUG"
        assert by_tc[conf_id]["confidence"] == "high"
        assert by_tc[def_id]["failure_category"] == "TEST_DEFINITION_ERROR"
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_separated_execution_functional_and_bug_statuses(client: TestClient) -> None:
    """Verify execution_state, functional_outcome, bug_classification, and warning statistics."""
    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "Separated Statuses Project",
            "base_url": "https://example.com",
            "allowed_domains": ["example.com"],
        },
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    try:
        db = SessionLocal()
        try:
            owner = db.query(User).order_by(User.id.asc()).first()
            specs = [
                ("Warn Only", "FE-W1", "passed", "All assertions passed with warnings", {
                    "execution_state": "COMPLETED",
                    "functional_outcome": "PASSED_WITH_WARNINGS",
                    "bug_classification": "INCONCLUSIVE",
                }, [{"source": "first_party", "relevance": "blocking_app_error", "message": "TypeError: x", "occurrences": 1}]),
                ("Strict JS Fail", "FE-S1", "failed", "Console errors detected", {
                    "execution_state": "COMPLETED",
                    "functional_outcome": "FAILED",
                    "error_code": "application_javascript_error",
                    "failure_category": "INCONCLUSIVE",
                    "js_impact": {"classification": "INCONCLUSIVE", "confidence": "low"},
                }, [{"source": "first_party", "relevance": "blocking_app_error", "message": "TypeError: y", "occurrences": 1}]),
                ("Genuine Assert Fail", "FE-F1", "failed", "Expected title mismatch", {
                    "execution_state": "COMPLETED",
                    "functional_outcome": "FAILED",
                }, None),
                ("Infra Crash", "FE-I1", "error", "Browser disconnected unexpectedly", {
                    "execution_state": "EXECUTION_ERROR",
                    "functional_outcome": "INCONCLUSIVE",
                    "failure_category": "INFRASTRUCTURE_ERROR",
                    "error_code": "browser_infrastructure_failure",
                }, None),
                ("Blocked Locator", "FE-B1", "error", "Element '#cta' not found", {
                    "execution_state": "COMPLETED",
                    "functional_outcome": "INCONCLUSIVE",
                    "failure_category": "BLOCKED",
                    "error_code": "element_not_found",
                }, None),
            ]
            tcs: list[TestCase] = []
            for title, code, *_ in specs:
                tc = TestCase(
                    project_id=project_id,
                    module_type="frontend",
                    title=title,
                    description=title,
                    category="functional",
                    severity="medium",
                    target_identifier="/",
                    structured_definition={"test_case_id": code, "priority": "P1", "start_url": "/", "steps": []},
                    expected_result="OK",
                    approval_status="approved",
                    version=1,
                )
                db.add(tc)
                tcs.append(tc)
            db.commit()
            for tc in tcs:
                db.refresh(tc)

            run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="completed",
                total_tests=len(specs),
                created_by=owner.id,
            )
            db.add(run)
            db.commit()
            db.refresh(run)

            for tc, (_, _, st, err, snap, c_errs) in zip(tcs, specs):
                db.add(
                    TestResult(
                        test_run_id=run.id,
                        test_case_id=tc.id,
                        status=st,
                        duration_ms=250,
                        actual_result=err,
                        error_description=None if st == "passed" else err,
                        console_errors=c_errs,
                        response_snapshot=snap,
                    )
                )
            db.commit()
            run_id = run.id
            tc_ids = [tc.id for tc in tcs]
        finally:
            db.close()

        rep_resp = client.post(f"/api/v1/runs/{run_id}/report")
        assert rep_resp.status_code == 200
        rep = rep_resp.json()

        stats = rep["statistics"]
        assert stats["total_test_cases"] == 5
        assert stats["passed_tests"] == 0
        assert stats["passed_with_warnings_tests"] == 1
        assert stats["failed_tests"] == 2
        assert stats["blocked_tests"] == 1
        assert stats["infrastructure_errors"] == 1
        assert stats["confirmed_bugs"] == 0
        assert stats["suspected_failures"] == 1
        assert stats["warning_percentage"] == 20.0
        assert stats["failure_percentage"] == 40.0

        by_tc = {item["test_case_id"]: item for item in rep["test_case_results"]}
        assert by_tc[tc_ids[0]]["execution_state"] == "COMPLETED"
        assert by_tc[tc_ids[0]]["functional_outcome"] == "PASSED_WITH_WARNINGS"
        assert by_tc[tc_ids[0]]["bug_classification"] == "INCONCLUSIVE"
        assert by_tc[tc_ids[0]]["execution_status"] == "passed_with_warnings"

        assert by_tc[tc_ids[1]]["execution_state"] == "COMPLETED"
        assert by_tc[tc_ids[1]]["functional_outcome"] == "FAILED"
        assert by_tc[tc_ids[1]]["bug_classification"] == "INCONCLUSIVE"

        assert by_tc[tc_ids[2]]["execution_state"] == "COMPLETED"
        assert by_tc[tc_ids[2]]["functional_outcome"] == "FAILED"
        assert by_tc[tc_ids[2]]["bug_classification"] == "POTENTIAL_BUG"

        assert by_tc[tc_ids[3]]["execution_state"] == "EXECUTION_ERROR"
        assert by_tc[tc_ids[3]]["functional_outcome"] == "INCONCLUSIVE"
        assert by_tc[tc_ids[3]]["bug_classification"] == "INFRASTRUCTURE_ERROR"

        assert by_tc[tc_ids[4]]["execution_state"] == "COMPLETED"
        assert by_tc[tc_ids[4]]["functional_outcome"] == "INCONCLUSIVE"
        assert by_tc[tc_ids[4]]["bug_classification"] == "BLOCKED"
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
