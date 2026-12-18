import http.server
import json
import socketserver
import threading

import pytest
from fastapi.testclient import TestClient

from app.automation.frontend_executor import FrontendExecutor
from app.automation.telemetry import TelemetryCollector, classify_console_error, classify_network_error
from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.main import app
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import EvidenceArtifact
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import get_current_user
from app.services.report_generator import ReportGeneratorService


def _start_telemetry_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/api/submit":
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error": "Internal Error"}')
                return

            if self.path == "/third-party-noise":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>Noise Page</title></head><body>
                    <h1>Healthy App</h1>
                    <script>
                      console.error("requestStorageAccess: Permission denied.");
                      console.error("requestStorageAccess: Permission denied.");
                      console.error("reCAPTCHA Timeout");
                      const ac = new AbortController();
                      fetch("https://www.clarity.ms/collect", {signal: ac.signal}).catch(() => {});
                      ac.abort();
                    </script>
                    </body></html>"""
                )
                return

            if self.path == "/app-js-error":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>App JS Error</title></head><body>
                    <h1>Broken App</h1>
                    <script>
                      setTimeout(() => {
                        const obj = undefined;
                        console.log(obj.data);
                      }, 50);
                    </script>
                    </body></html>"""
                )
                return

            if self.path == "/app-http-500":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>HTTP 500 Page</title></head><body>
                    <h1>500 Trigger</h1>
                    <script>fetch('/api/submit').catch(() => {});</script>
                    </body></html>"""
                )
                return

            self.send_response(404)
            self.end_headers()

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = ThreadedServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_browser_notices_do_not_fail_a_test_but_script_errors_do() -> None:
    from app.automation.playwright_services import AssertionEngine

    def entry(text: str, **extra) -> dict:
        return classify_console_error(
            text, page_url="https://qwaiting.com/calls", allowed_domains=["qwaiting.com"], **extra
        )

    notice = entry(
        "The Content Security Policy directive 'upgrade-insecure-requests' is ignored when delivered "
        "in a report-only policy."
    )
    assert notice["relevance"] == "browser_notice"
    AssertionEngine.verify_post_run_checks({}, [notice], [])

    real_block = entry("Refused to load the script because it violates the Content Security Policy directive.")
    crash = entry("TypeError: x is ignored when delivered in a report-only policy", is_pageerror=True)
    assert real_block["relevance"] == crash["relevance"] == "blocking_app_error"
    with pytest.raises(AssertionError) as failure:
        AssertionEngine.verify_post_run_checks({}, [notice, real_block, real_block], [])
    assert str(failure.value) == f"Console errors detected: {real_block['message']}"


def test_console_and_network_classification_and_deduplication() -> None:
    allowed = ["qwaiting.com"]
    c1 = classify_console_error("requestStorageAccess: Permission denied.", page_url="https://qwaiting.com/signup", allowed_domains=allowed, test_case_id=116)
    c2 = classify_console_error("reCAPTCHA Timeout", page_url="https://qwaiting.com/signup", allowed_domains=allowed, test_case_id=116)
    c3 = classify_console_error("Cannot read properties of undefined (reading 'data')", page_url="https://qwaiting.com/signup", is_pageerror=True, allowed_domains=allowed, test_case_id=116)

    assert c1["source"] == "third_party" and c1["relevance"] == "third_party_noise"
    assert c2["source"] == "third_party" and c2["relevance"] == "third_party_noise"
    assert c3["source"] == "first_party" and c3["relevance"] == "blocking_app_error"

    n1 = classify_network_error("https://clarity.ms/collect", failure="net::ERR_ABORTED", resource_type="fetch", allowed_domains=allowed, test_case_id=116)
    n2 = classify_network_error("https://flagcdn.com/w40/xa.png", failure="net::ERR_BLOCKED_BY_ORB", resource_type="image", allowed_domains=allowed, test_case_id=116)
    n3 = classify_network_error("https://qwaiting.com/api/signup", status=500, resource_type="xhr", allowed_domains=allowed, test_case_id=116)

    assert n1["source"] == "analytics" and n1["relevance"] == "third_party_noise"
    assert n2["source"] == "third_party" and n2["relevance"] == "optional_asset_noise"
    assert n3["source"] == "first_party" and n3["relevance"] == "relevant_http_error"

    collector = TelemetryCollector(allowed_domains=allowed, test_case_id=116)
    collector.record_console("requestStorageAccess: Permission denied.", page_url="https://qwaiting.com/signup")
    collector.record_console("requestStorageAccess: Permission denied.", page_url="https://qwaiting.com/signup")
    assert len(collector.console_errors) == 1
    assert collector.console_errors[0]["occurrences"] == 2
    assert collector.console_errors[0]["timestamp"]
    assert collector.console_errors[0]["test_case_id"] == 116


def test_real_browser_console_and_network_monitoring() -> None:
    server, port = _start_telemetry_server()
    base = f"http://127.0.0.1:{port}"
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        project = Project(
            owner_id=user.id,
            name="Telemetry Monitoring Suite",
            base_url=base,
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        project_id = project.id

        now = utc_now()
        tc_noise = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="Third-party noise should not block valid test",
            description="Verifies third-party console/analytics noise does not fail healthy page.",
            category="functional",
            severity="medium",
            target_identifier="/third-party-noise",
            structured_definition={
                "test_case_id": "FE-960",
                "start_url": "/third-party-noise",
                "steps": [{"action": "assert_title", "expected_text": "Noise Page"}],
            },
            expected_result="Page loads without first-party errors",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        tc_js = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="First-party JS error fails test",
            description="Verifies uncaught TypeError fails the test.",
            category="functional",
            severity="high",
            target_identifier="/app-js-error",
            structured_definition={
                "test_case_id": "FE-961",
                "start_url": "/app-js-error",
                "steps": [
                    {"action": "assert_title", "expected_text": "App JS Error"},
                    {"action": "wait_for_text", "expected_text": "Broken App"},
                ],
            },
            expected_result="No uncaught JS errors",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        tc_500 = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="First-party HTTP 500 fails test",
            description="Verifies first-party 500 API error fails the test.",
            category="functional",
            severity="high",
            target_identifier="/app-http-500",
            structured_definition={
                "test_case_id": "FE-962",
                "start_url": "/app-http-500",
                "steps": [{"action": "assert_title", "expected_text": "HTTP 500 Page"}],
            },
            expected_result="No 5xx API errors",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        db.add_all([tc_noise, tc_js, tc_500])
        db.commit()
        for t in (tc_noise, tc_js, tc_500):
            db.refresh(t)

        run = TestRun(
            project_id=project_id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=3,
            created_by=user.id,
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        FrontendExecutor(db).execute_run(run, project, [tc_noise, tc_js, tc_500], allow_local=True)

        assert run.status == "completed"
        assert run.passed_tests == 1
        assert run.failed_tests == 2

        results = {
            r.test_case_id: r
            for r in db.query(TestResult).filter(TestResult.test_run_id == run.id).all()
        }
        r_noise = results[tc_noise.id]
        assert r_noise.status == "passed"
        assert r_noise.console_errors is not None
        assert all(e["relevance"] == "third_party_noise" for e in r_noise.console_errors)
        # Duplicate requestStorageAccess messages deduplicated into 1 entry with occurrences == 2
        rsa_entries = [e for e in r_noise.console_errors if "requestStorageAccess" in e["message"]]
        assert len(rsa_entries) == 1 and rsa_entries[0]["occurrences"] == 2

        assert results[tc_js.id].status == "failed"
        assert results[tc_js.id].response_snapshot["error_code"] == "application_javascript_error"

        assert results[tc_500.id].status == "failed"
        assert "5xx" in (results[tc_500.id].error_description or "")
        assert results[tc_500.id].redacted_request is not None
        assert len(results[tc_500.id].redacted_request["captured_requests"]) >= 1
        assert len(results[tc_500.id].response_snapshot["captured_responses"]) >= 1

        report = ReportGeneratorService(db).build_execution_report(run, project)
        rep_500 = [r for r in report.test_case_results if r.test_case_id == tc_500.id][0]
        assert rep_500.evidence.api_request is not None
        assert rep_500.evidence.api_response is not None
        assert len(rep_500.evidence.screenshots) >= 1
        assert len(rep_500.evidence.traces) >= 1

        # Verify uncorroborated JS error with fail_on_console_error=False -> PASSED_WITH_WARNINGS + INCONCLUSIVE
        tc_js_warn = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="JS warning when strict console policy disabled",
            description="All assertions pass despite uncaught JS error when fail_on_console_error=False.",
            category="functional",
            severity="medium",
            target_identifier="/app-js-error",
            structured_definition={
                "test_case_id": "FE-963",
                "start_url": "/app-js-error",
                "steps": [
                    {"action": "assert_title", "expected_text": "App JS Error"},
                    {"action": "wait_for_text", "expected_text": "Broken App"},
                ],
                "checks": {"fail_on_console_error": False, "fail_on_network_5xx": True},
            },
            expected_result="Functional assertions pass with JS warning",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        db.add(tc_js_warn)
        db.commit()
        db.refresh(tc_js_warn)

        warn_run = TestRun(
            project_id=project_id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=1,
            created_by=user.id,
        )
        db.add(warn_run)
        db.commit()
        db.refresh(warn_run)

        FrontendExecutor(db).execute_run(warn_run, project, [tc_js_warn], allow_local=True)
        assert warn_run.status == "completed"
        assert warn_run.passed_tests == 1
        assert warn_run.failed_tests == 0

        warn_report = ReportGeneratorService(db).build_execution_report(warn_run, project)
        assert warn_report.statistics.passed_with_warnings_tests == 1
        assert warn_report.statistics.failed_tests == 0
        assert warn_report.statistics.failure_percentage == 0.0
        assert warn_report.statistics.warning_percentage == 100.0
        warn_item = warn_report.test_case_results[0]
        assert warn_item.execution_state == "COMPLETED"
        assert warn_item.functional_outcome == "PASSED_WITH_WARNINGS"
        assert warn_item.bug_classification == "INCONCLUSIVE"
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
        server.shutdown()
        server.server_close()


def test_api_correlation_attribution_redaction_and_evidence_counts() -> None:
    """Verify evidence-based API correlation, attribution, redaction, and consistent counts."""
    from app.automation.telemetry import (
        TelemetryCollector,
        classify_network_error,
        compute_evidence_counts,
        correlate_js_errors_with_api_requests,
    )
    from app.security.redaction import redact_sensitive_data, redact_url

    allowed = ["qwaiting.com"]
    col = TelemetryCollector(allowed_domains=allowed, test_case_id=200)

    # First-party JS error occurring twice + third-party error + unknown-origin error
    stack_with_secret = (
        "TypeError: Cannot read properties of undefined (reading 'data')\n"
        "    at submitForm (https://qwaiting.com/assets/app.js?token=SecretTok99&page=1:42:10)"
    )
    col.record_console(
        "Cannot read properties of undefined (reading 'data') authorization=Bearer TopSecret123",
        page_url="https://qwaiting.com/signup?access_key=AKIA999&tab=step1",
        stack=stack_with_secret,
        is_pageerror=True,
    )
    col.record_console(
        "Cannot read properties of undefined (reading 'data') authorization=Bearer TopSecret123",
        page_url="https://qwaiting.com/signup?access_key=AKIA999&tab=step1",
        stack=stack_with_secret,
        is_pageerror=True,
    )
    col.record_console(
        "Third-party tracker warning",
        page_url="https://qwaiting.com/signup",
        location_url="https://www.googletagmanager.com/gtm.js",
    )
    col.record_console(
        "Inline anonymous script error",
        page_url="https://qwaiting.com/signup",
        location_url="",
    )

    assert len(col.console_errors) == 3
    fp_err, tp_err, unk_err = col.console_errors
    assert fp_err["attribution"] == "FIRST_PARTY"
    assert fp_err["occurrences"] == 2
    assert tp_err["attribution"] == "THIRD_PARTY"
    assert unk_err["attribution"] == "UNKNOWN"

    # Sensitive values redacted in console message, page_url, location_url, and stack
    assert "SecretTok99" not in (fp_err["stack"] or "")
    assert "SecretTok99" not in (fp_err["location_url"] or "")
    assert "AKIA999" not in fp_err["url"]
    assert "TopSecret123" not in fp_err["message"]
    assert "tab=step1" in fp_err["url"]

    # Stamp timestamps for correlation tests
    fp_err["_ts"] = 50.0
    tp_err["_ts"] = 50.0
    unk_err["_ts"] = 50.0

    # Requests: 1) GA 200 (must NOT correlate), 2) first-party 200 (must NOT correlate), 3) first-party 500 (MUST correlate)
    requests_log = [
        {
            "method": "GET",
            "url": "https://www.google-analytics.com/g/collect?v=2",
            "resource_type": "xhr",
            "timestamp": "2026-12-09T12:00:00Z",
            "_ts": 49.0,
        },
        {
            "method": "GET",
            "url": "https://qwaiting.com/api/config?api_key=Key123",
            "resource_type": "fetch",
            "timestamp": "2026-12-09T12:00:00Z",
            "_ts": 49.2,
        },
        {
            "method": "POST",
            "url": "https://qwaiting.com/api/signup?client_secret=CSec99&mode=live",
            "resource_type": "xhr",
            "timestamp": "2026-12-09T12:00:00Z",
            "_ts": 49.5,
        },
    ]
    responses_log = [
        {"url": "https://www.google-analytics.com/g/collect?v=2", "status": 200, "content_type": "text/plain"},
        {"url": "https://qwaiting.com/api/config?api_key=[REDACTED]", "status": 200, "content_type": "application/json"},
        {"url": "https://qwaiting.com/api/signup?client_secret=[REDACTED]&mode=live", "status": 500, "content_type": "application/json"},
    ]
    network_errors = [
        classify_network_error(
            "https://qwaiting.com/api/signup?client_secret=CSec99&mode=live",
            status=500,
            resource_type="xhr",
            allowed_domains=allowed,
        )
    ]

    correlate_js_errors_with_api_requests(
        col.console_errors,
        requests_log,
        responses_log,
        network_errors,
        allowed_domains=allowed,
    )

    correlated = fp_err.get("correlated_api_requests") or []
    assert len(correlated) == 1
    assert "/api/signup" in correlated[0]["url"]
    assert "CSec99" not in correlated[0]["url"]
    assert "mode=live" in correlated[0]["url"]
    assert correlated[0]["attribution"] == "FIRST_PARTY"
    assert correlated[0]["correlation_status"] == "CORRELATED"
    assert correlated[0]["correlation_confidence"] == "HIGH"

    # Third-party attribution & unknown origin network classification
    tp_net = classify_network_error(
        "https://stats.g.doubleclick.net/collect",
        status=500,
        resource_type="xhr",
        allowed_domains=allowed,
    )
    assert tp_net["attribution"] == "THIRD_PARTY"
    unk_net = classify_network_error("", status=500, resource_type="xhr", allowed_domains=allowed)
    assert unk_net["attribution"] == "UNKNOWN"

    # Redaction of query params, headers, and bodies
    redacted_url = redact_url("https://api.example.com/v1?access_key=A1&password=P2&session=S3&ok=yes")
    assert "A1" not in redacted_url and "P2" not in redacted_url and "S3" not in redacted_url
    assert "ok=yes" in redacted_url

    redacted_payload = redact_sensitive_data(
        {
            "headers": {"authorization": "Bearer xyz", "cookie": "sid=abc", "x-request-id": "req-1"},
            "body": {"password": "pw", "client_secret": "cs", "email": "qa@example.com"},
        }
    )
    assert redacted_payload["headers"]["authorization"] == "[REDACTED]"
    assert redacted_payload["headers"]["cookie"] == "[REDACTED]"
    assert redacted_payload["headers"]["x-request-id"] == "req-1"
    assert redacted_payload["body"]["password"] == "[REDACTED]"
    assert redacted_payload["body"]["client_secret"] == "[REDACTED]"
    assert redacted_payload["body"]["email"] == "qa@example.com"

    # Consistent evidence counts
    redacted_reqs = [
        {"method": r["method"], "url": redact_url(r["url"]), "resource_type": r["resource_type"]}
        for r in requests_log
    ]
    counts = compute_evidence_counts(col.console_errors, redacted_reqs)
    assert counts["unique_js_errors"] == 3
    assert counts["total_js_error_occurrences"] == 4
    assert counts["first_party_error_count"] == 2
    assert counts["third_party_error_count"] == 1
    assert counts["unknown_origin_error_count"] == 1
    assert counts["correlated_api_request_count"] == 1
    assert counts["uncorrelated_api_request_count"] == 2


def test_chunk_4_1_redaction_unknown_origin_request_matching_and_counts() -> None:
    """Regression tests for Chunk 4.1: JSON/form redaction, UNKNOWN attribution, request_id matching, counts, and binary masking."""
    import json as _json
    from app.automation.frontend_executor import _mask_sensitive_inputs
    from app.automation.telemetry import (
        TelemetryCollector,
        classify_console_error,
        classify_network_error,
        compute_evidence_counts,
        correlate_js_errors_with_api_requests,
        evaluate_js_error_impact,
    )
    from app.security.redaction import redact_sensitive_data

    # 1-3. JSON string redaction (password, client_secret, nested objects, values with spaces, invalid JSON)
    raw_json = '{"password":"supersecret","client_secret":"cs with spaces","nested":{"access_key":"AKIA123"},"email":"qa@example.com","note":"hello world"}'
    red_json = _json.loads(redact_sensitive_data(raw_json))
    assert red_json["password"] == "[REDACTED]"
    assert red_json["client_secret"] == "[REDACTED]"
    assert red_json["nested"]["access_key"] == "[REDACTED]"
    assert red_json["email"] == "qa@example.com"
    assert red_json["note"] == "hello world"

    space_pw_json = '{"password": "my secret pass with spaces", "email": "qa@example.com"}'
    red_space = _json.loads(redact_sensitive_data(space_pw_json))
    assert red_space["password"] == "[REDACTED]"
    assert red_space["email"] == "qa@example.com"

    # Invalid JSON does not crash and form-encoded body is redacted
    assert isinstance(redact_sensitive_data("{broken json password=abc"), str)
    form_red = redact_sensitive_data("username=alice&password=secret123&token=tok99")
    assert "secret123" not in form_red and "tok99" not in form_red and "username=alice" in form_red

    # 4-5. Unknown-origin attribution when allowed_domains is empty -> UNKNOWN, NOT FIRST_PARTY
    c_unk = classify_console_error(
        "Uncaught Error: boom",
        page_url="https://unknown.example.com/page",
        location_url="https://unknown.example.com/app.js",
        allowed_domains=[],
    )
    assert c_unk["attribution"] == "UNKNOWN"
    n_unk = classify_network_error(
        "https://unknown.example.com/api/data",
        status=500,
        resource_type="xhr",
        allowed_domains=[],
    )
    assert n_unk["attribution"] == "UNKNOWN"

    # Unknown-origin request must NOT become confirmed first-party API evidence
    col_unk = TelemetryCollector(allowed_domains=[], test_case_id=300)
    col_unk.record_console(
        "Cannot read properties of undefined (reading 'data')",
        page_url="https://unknown.example.com/",
        location_url="https://unknown.example.com/app.js",
        is_pageerror=True,
    )
    col_unk.console_errors[0]["_ts"] = 10.0
    correlate_js_errors_with_api_requests(
        col_unk.console_errors,
        [{"request_id": "u1", "method": "GET", "url": "https://unknown.example.com/api/data", "resource_type": "xhr", "timestamp": "t", "_ts": 9.5}],
        [{"request_id": "u1", "method": "GET", "url": "https://unknown.example.com/api/data", "status": 500, "resource_type": "xhr", "_ts": 9.6}],
        [n_unk],
        allowed_domains=[],
    )
    assert "correlated_api_requests" not in col_unk.console_errors[0]
    impact_unk = evaluate_js_error_impact(
        col_unk.console_errors, [n_unk], steps_succeeded=True, has_functional_failure=False
    )
    assert impact_unk["has_failed_api_correlation"] is False
    assert impact_unk["classification"] == "INCONCLUSIVE"

    # 6. Two requests to the same URL with different responses (200 vs 500) matched accurately by request_id
    allowed = ["qwaiting.com"]
    col_dup = TelemetryCollector(allowed_domains=allowed, test_case_id=301)
    col_dup.record_console(
        "Cannot read properties of undefined (reading 'data')",
        page_url="https://qwaiting.com/items",
        location_url="https://qwaiting.com/app.js",
        is_pageerror=True,
    )
    col_dup.record_console(
        "Secondary error referencing same failed request",
        page_url="https://qwaiting.com/items",
        location_url="https://qwaiting.com/app.js",
        is_pageerror=True,
    )
    col_dup.console_errors[0]["_ts"] = 20.0
    col_dup.console_errors[1]["_ts"] = 20.1

    reqs = [
        {"request_id": "r1", "method": "GET", "url": "https://qwaiting.com/api/items", "resource_type": "fetch", "timestamp": "t1", "_ts": 18.0},
        {"request_id": "r2", "method": "POST", "url": "https://qwaiting.com/api/items", "resource_type": "fetch", "timestamp": "t2", "_ts": 19.5},
    ]
    resps = [
        {"request_id": "r1", "method": "GET", "url": "https://qwaiting.com/api/items", "status": 200, "resource_type": "fetch", "_ts": 18.1},
        {"request_id": "r2", "method": "POST", "url": "https://qwaiting.com/api/items", "status": 500, "resource_type": "fetch", "_ts": 19.6},
    ]
    net_errs = [
        {"request_id": "r2", **classify_network_error("https://qwaiting.com/api/items", status=500, resource_type="fetch", allowed_domains=allowed)}
    ]
    correlate_js_errors_with_api_requests(
        col_dup.console_errors, reqs, resps, net_errs, allowed_domains=allowed
    )
    # Only the 500 POST (r2) is correlated, NOT the 200 GET (r1)
    c0 = col_dup.console_errors[0]["correlated_api_requests"]
    assert len(c0) == 1 and c0[0]["capture_key"] == "r2" and c0[0]["status"] == 500

    # 7-8. Multiple errors referencing same API request -> counted once; empty captured_requests -> 0 correlated
    counts_with_reqs = compute_evidence_counts(col_dup.console_errors, reqs)
    assert counts_with_reqs["correlated_api_request_count"] == 1
    assert counts_with_reqs["uncorrelated_api_request_count"] == 1

    counts_no_reqs = compute_evidence_counts(col_dup.console_errors, [])
    assert counts_no_reqs["correlated_api_request_count"] == 0
    assert counts_no_reqs["uncorrelated_api_request_count"] == 0

    # 12. _mask_sensitive_inputs handles fake page safely without crashing
    class _FakePage:
        def evaluate(self, script: str) -> None:
            assert 'input[type="password"]' in script
            assert "secret" in script

    _mask_sensitive_inputs(_FakePage())  # type: ignore[arg-type]


def test_video_is_recorded_for_test_passwords_but_not_for_real_credentials() -> None:
    from app.automation.frontend_executor import _may_record_video

    def steps(selector: str, value: str) -> dict:
        return {"steps": [{"action": "fill", "selector": selector, "value": value}]}

    signup = steps('input[name="password"]', "MadeUp123!")
    assert _may_record_video(signup, {}, None) is True
    assert _may_record_video(signup, {"{{AUTH_PASSWORD}}": "pw"}, None) is False, "a login profile is in use"
    assert _may_record_video(signup, {}, "state.json") is False, "a saved session is in use"
    assert _may_record_video(steps("#password", "{{AUTH_PASSWORD}}"), {}, None) is False
    assert _may_record_video(steps("#api_key", "k"), {}, None) is False


def test_chunk_4_2_durable_request_ids_and_binary_evidence_protection() -> None:
    """Verify durable WeakKeyDictionary request capture IDs, out-of-order/same-URL matching,
    real Playwright event & input masking lifecycle, and trace/video sensitive-session policies."""
    from types import SimpleNamespace
    from app.automation.browser_engine import BrowserConfig, BrowserContextManager, BrowserManager, PageManager
    from app.automation.frontend_executor import (
        _SENSITIVE_MASK_INIT_JS,
        _is_sensitive_test_session,
        _mask_sensitive_inputs,
    )
    from app.automation.telemetry import TelemetryCollector, _match_response_for_request

    # 1. Durable monotonic request IDs across request/response/failure for same object
    col = TelemetryCollector(allowed_domains=["127.0.0.1"], test_case_id=400)
    req_obj_1 = SimpleNamespace(url="http://127.0.0.1/api/items", method="GET", resource_type="fetch")
    req_obj_2 = SimpleNamespace(url="http://127.0.0.1/api/items", method="POST", resource_type="fetch")
    id1_a = col.get_request_id(req_obj_1)
    id1_b = col.get_request_id(req_obj_1)
    id2 = col.get_request_id(req_obj_2)
    assert id1_a == id1_b == "req_000001"
    assert id2 == "req_000002"

    # 2. Out-of-order responses for same URL matched one-to-one by request_id
    reqs = [
        {"request_id": id1_a, "method": "GET", "url": "http://127.0.0.1/api/items", "resource_type": "fetch", "_ts": 1.0},
        {"request_id": id2, "method": "POST", "url": "http://127.0.0.1/api/items", "resource_type": "fetch", "_ts": 1.1},
    ]
    resps_out_of_order = [
        {"request_id": id2, "method": "POST", "url": "http://127.0.0.1/api/items", "status": 500, "resource_type": "fetch", "_ts": 1.2},
        {"request_id": id1_a, "method": "GET", "url": "http://127.0.0.1/api/items", "status": 200, "resource_type": "fetch", "_ts": 1.3},
    ]
    used: set[int] = set()
    m1 = _match_response_for_request(reqs[0], resps_out_of_order, used)
    m2 = _match_response_for_request(reqs[1], resps_out_of_order, used)
    assert m1["status"] == 200 and m1["request_id"] == id1_a
    assert m2["status"] == 500 and m2["request_id"] == id2

    # 3-4. Sensitive session detection disables trace snapshots & video recording
    assert _is_sensitive_test_session({"steps": []}, {"{{AUTH_PASSWORD}}": "pw"}, None) is True
    assert _is_sensitive_test_session({"steps": [{"action": "fill", "selector": "#api_key", "value": "k"}]}, {}, None) is True
    assert _is_sensitive_test_session({"steps": [{"action": "click", "selector": "#submit"}]}, {}, None) is False
    assert BrowserConfig().trace_snapshots is False

    # 5-8. Real Playwright browser test: event lifecycle request_ids + masking password/token/api_key/textarea
    with BrowserManager(browser_type="chromium", headless=True) as bm:
        ctx_mgr = BrowserContextManager(bm)
        cfg = BrowserConfig(record_video=False, record_trace=True, trace_snapshots=False)
        ctx = ctx_mgr.open_isolated_context(cfg)
        try:
            ctx.add_init_script(_SENSITIVE_MASK_INIT_JS)
            real_col = TelemetryCollector(allowed_domains=["example.com"], test_case_id=401)
            page = PageManager.create_page(
                ctx,
                console_errors=real_col.console_errors,
                network_errors=real_col.network_errors,
                telemetry=real_col,
            )
            captured_req_ids: list[str] = []
            captured_resp_ids: list[str] = []
            page.on("request", lambda r: captured_req_ids.append(real_col.get_request_id(r)))
            page.on("response", lambda resp: captured_resp_ids.append(real_col.get_request_id(resp.request)))

            page.set_content(
                """
                <html><body>
                  <form id="sec-form" onsubmit="event.preventDefault(); window.__submitted = new FormData(this).get('api_token');">
                    <input id="pw" type="password" value="pw-val" />
                    <input id="tok" name="api_token" type="text" value="tok-val" />
                    <input id="ak" placeholder="Enter API Key" type="text" value="ak-val" />
                    <input id="ac" autocomplete="one-time-code" type="text" value="123456" />
                    <textarea id="sec_ta" name="client_secret">ta-secret</textarea>
                    <div id="ce" contenteditable="true" data-sensitive="true">ce-secret</div>
                    <button id="sub-btn" type="submit">Submit</button>
                  </form>
                </body></html>
                """
            )
            _mask_sensitive_inputs(page)

            # Verify visual masking applied without mutating input type, value, or form submission
            states = page.evaluate(
                """() => ({
                    pwType: document.getElementById('pw').type,
                    pwVal: document.getElementById('pw').value,
                    tokType: document.getElementById('tok').type,
                    tokVal: document.getElementById('tok').value,
                    tokMask: document.getElementById('tok').style.webkitTextSecurity,
                    akType: document.getElementById('ak').type,
                    akVal: document.getElementById('ak').value,
                    akMask: document.getElementById('ak').style.webkitTextSecurity,
                    acType: document.getElementById('ac').type,
                    acMask: document.getElementById('ac').style.webkitTextSecurity,
                    taMask: document.getElementById('sec_ta').style.webkitTextSecurity,
                    taVal: document.getElementById('sec_ta').value,
                    ceMask: document.getElementById('ce').style.webkitTextSecurity,
                })"""
            )
            assert states["pwType"] == "password" and states["pwVal"] == "pw-val"
            assert states["tokType"] == "text" and states["tokVal"] == "tok-val" and states["tokMask"] == "disc"
            assert states["akType"] == "text" and states["akVal"] == "ak-val" and states["akMask"] == "disc"
            assert states["acType"] == "text" and states["acMask"] == "disc"
            assert states["taMask"] == "disc" and states["taVal"] == "ta-secret"
            assert states["ceMask"] == "disc"

            # Verify form submission behavior remains intact
            page.click("#sub-btn")
            assert page.evaluate("() => window.__submitted") == "tok-val"

            # Verify MutationObserver masks dynamically inserted sensitive fields without changing type/value
            page.evaluate(
                """() => {
                    const box = document.createElement('div');
                    box.innerHTML = `
                        <input id="dyn_pw" type="password" value="d-pw" />
                        <input id="dyn_tok" name="auth_token" type="text" value="d-tok" />
                        <input id="dyn_api" name="api_key" type="text" value="d-api" />
                        <input id="dyn_acc" name="access_key" type="text" value="d-acc" />
                        <textarea id="dyn_ta" name="secret_notes">d-ta</textarea>
                        <div id="dyn_ce" contenteditable="true" aria-label="Secret Token">d-ce</div>
                    `;
                    document.body.appendChild(box);
                }"""
            )
            page.wait_for_function("() => document.getElementById('dyn_ce') && document.getElementById('dyn_ce').dataset.wtMasked === '1'")
            dyn_states = page.evaluate(
                """() => ({
                    pwMask: document.getElementById('dyn_pw').style.webkitTextSecurity,
                    tokType: document.getElementById('dyn_tok').type,
                    tokVal: document.getElementById('dyn_tok').value,
                    tokMask: document.getElementById('dyn_tok').style.webkitTextSecurity,
                    apiType: document.getElementById('dyn_api').type,
                    apiMask: document.getElementById('dyn_api').style.webkitTextSecurity,
                    accType: document.getElementById('dyn_acc').type,
                    accMask: document.getElementById('dyn_acc').style.webkitTextSecurity,
                    taMask: document.getElementById('dyn_ta').style.webkitTextSecurity,
                    ceMask: document.getElementById('dyn_ce').style.webkitTextSecurity,
                })"""
            )
            assert dyn_states["pwMask"] == "disc"
            assert dyn_states["tokType"] == "text" and dyn_states["tokVal"] == "d-tok" and dyn_states["tokMask"] == "disc"
            assert dyn_states["apiType"] == "text" and dyn_states["apiMask"] == "disc"
            assert dyn_states["accType"] == "text" and dyn_states["accMask"] == "disc"
            assert dyn_states["taMask"] == "disc"
            assert dyn_states["ceMask"] == "disc"

            # Screenshot still succeeds with masked inputs
            png = page.screenshot(full_page=False)
            assert len(png) > 100
        finally:
            ctx_mgr.finalize_and_close(ctx)


def test_chunk_4_3_end_to_end_playwright_telemetry_and_evidence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end verification of real Playwright request IDs, API correlation,
    redaction, trace/video protection, MySQL persistence, and Evidence API authorization."""

    class E2EHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/api/items"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(b'{"items": ["a", "b"]}')
                return
            if self.path.startswith("/api/thirdparty"):
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(b'{"error": "third-party"}')
                return
            if self.path.startswith("/e2e-telemetry"):
                port_num = self.server.server_address[1]
                html = f"""
                <html>
                  <head><title>E2E Telemetry</title></head>
                  <body>
                    <h1>E2E Telemetry Page</h1>
                    <form id="e2e-form">
                      <input id="pw" type="password" value="pw-hidden" />
                      <input id="api_key" name="api_key" type="text" value="ak-hidden" />
                    </form>
                    <script>
                      window.__done = false;
                      (async () => {{
                        await fetch('/api/items?api_key=TestApiKey99&view=list');
                        try {{
                          await fetch('http://localhost:{port_num}/api/thirdparty');
                        }} catch (_) {{}}
                        try {{
                          await fetch('http://127.0.0.1:1/api/netfail');
                        }} catch (_) {{}}
                        const res = await fetch('/api/items?token=TestTok88', {{
                          method: 'POST',
                          headers: {{
                            'Content-Type': 'application/json',
                            'Authorization': 'Bearer TestBearerSecret77'
                          }},
                          body: JSON.stringify({{ password: 'TestSecretPassValue', item: 'ok' }})
                        }});
                        window.__done = true;
                        setTimeout(() => {{
                          const d = document.createElement('div');
                          d.id = 'e2e-done';
                          d.textContent = 'done';
                          document.body.appendChild(d);
                          throw new TypeError("Cannot read properties of undefined (reading 'data') authorization=Bearer TestConsoleSecret66");
                        }}, 10);
                      }})();
                    </script>
                  </body>
                </html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                _ = self.rfile.read(length)
            if self.path.startswith("/api/items"):
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error": "server failure"}')
                return
            self.send_response(404)
            self.end_headers()

    class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True

    server = ThreadedTCPServer(("127.0.0.1", 0), E2EHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        project = Project(
            owner_id=user.id,
            name="Chunk 4.3 E2E Telemetry Project",
            base_url=base,
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        project_id = project.id

        now = utc_now()
        tc_corr = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="[FE-430] E2E Request IDs, Correlation & Redaction",
            description="Verifies real Playwright capture, correlation, and redaction",
            category="functional",
            severity="high",
            target_identifier="/e2e-telemetry",
            structured_definition={
                "test_case_id": "FE-430",
                "start_url": "/e2e-telemetry",
                "steps": [
                    {"action": "assert_title", "expected_text": "E2E Telemetry"},
                    {"action": "wait_for_text", "expected_text": "E2E Telemetry Page"},
                    {"action": "wait_for_text", "selector": "#e2e-done", "expected_text": "done"},
                ],
                "checks": {"fail_on_console_error": True, "fail_on_network_5xx": False},
            },
            expected_result="Correlates failed POST with JS error and redacts secrets",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        tc_sens = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="[FE-431] Sensitive Session Trace & Video Policy",
            description="Verifies sensitive session disables trace snapshots and video recording",
            category="security",
            severity="medium",
            target_identifier="/e2e-telemetry",
            structured_definition={
                "test_case_id": "FE-431",
                "start_url": "/e2e-telemetry",
                "steps": [
                    {"action": "fill", "selector": "#api_key", "value": "dummy-api-key"},
                    {"action": "assert_visible", "selector": "#pw"},
                ],
                "checks": {"fail_on_console_error": False, "fail_on_network_5xx": False},
            },
            expected_result="Masks sensitive fields and disables video/trace snapshots",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        db.add_all([tc_corr, tc_sens])
        db.commit()
        db.refresh(tc_corr)
        db.refresh(tc_sens)

        run = TestRun(
            project_id=project_id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=2,
            created_by=user.id,
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        monkeypatch.setattr(settings, "DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS", True)
        FrontendExecutor(db).execute_run(run, project, [tc_corr, tc_sens], allow_local=True)
        db.refresh(run)
        assert run.status == "completed"

        results = {
            r.test_case_id: r
            for r in db.query(TestResult).filter(TestResult.test_run_id == run.id).all()
        }
        r_corr = results[tc_corr.id]
        r_sens = results[tc_sens.id]

        # 1. Request ID uniqueness & full lifecycle matching across GET (200), POST (500), thirdparty, and netfail
        cap_reqs = (r_corr.redacted_request or {}).get("captured_requests") or []
        req_ids = [r.get("request_id") for r in cap_reqs]
        assert len(cap_reqs) >= 3
        assert all(isinstance(rid, str) and rid.startswith("req_") for rid in req_ids)
        assert len(req_ids) == len(set(req_ids))

        cap_resps = (r_corr.response_snapshot or {}).get("captured_responses") or []
        get_post_reqs = [r for r in cap_reqs if r.get("method") in ("GET", "POST")]
        assert len(get_post_reqs) >= 3
        for req in get_post_reqs:
            if "/api/netfail" in str(req.get("url", "")):
                netfail_matches = [
                    e for e in (r_corr.network_errors or [])
                    if e.get("request_id") == req.get("request_id")
                ]
                assert len(netfail_matches) >= 1
                assert netfail_matches[0].get("request_id") == req.get("request_id")
                assert netfail_matches[0].get("url") == req.get("url")
                assert netfail_matches[0].get("resource_type") == req.get("resource_type")
            else:
                resp_matches = [
                    resp for resp in cap_resps
                    if resp.get("request_id") == req.get("request_id")
                ]
                assert len(resp_matches) == 1
                resp = resp_matches[0]
                assert resp.get("request_id") == req.get("request_id")
                assert resp.get("method") == req.get("method")
                assert resp.get("url") == req.get("url")
                if "/api/items" in str(req.get("url", "")) and req.get("method") == "GET":
                    assert resp.get("status") == 200
                elif "/api/items" in str(req.get("url", "")) and req.get("method") == "POST":
                    assert resp.get("status") == 500
                    post_net_errs = [
                        e for e in (r_corr.network_errors or [])
                        if e.get("request_id") == req.get("request_id")
                    ]
                    assert len(post_net_errs) == 1
                    assert post_net_errs[0].get("status") == 500

        # 2. Correlation: POST /api/items (500, FIRST_PARTY) correlated; GET 200 & THIRD_PARTY localhost NOT correlated
        js_errs = [
            e for e in (r_corr.console_errors or [])
            if isinstance(e, dict) and "Cannot read properties of undefined" in str(e.get("message", ""))
        ]
        assert len(js_errs) == 1
        correlated = js_errs[0].get("correlated_api_requests") or []
        assert any(c.get("method") == "POST" and "/api/items" in str(c.get("url", "")) and c.get("status") == 500 for c in correlated)
        assert not any(c.get("method") == "GET" and "/api/items" in str(c.get("url", "")) for c in correlated)
        assert not any("localhost" in str(c.get("url", "")) for c in correlated)

        # 3. Redaction of query params, JSON body, Authorization header, and console message
        persisted_blob = json.dumps(
            {
                "req": r_corr.redacted_request,
                "snap": r_corr.response_snapshot,
                "console": r_corr.console_errors,
                "net": r_corr.network_errors,
                "err": r_corr.error_description,
            }
        )
        for secret_val in (
            "TestApiKey99",
            "TestTok88",
            "TestSecretPassValue",
            "TestBearerSecret77",
            "TestConsoleSecret66",
        ):
            assert secret_val not in persisted_blob

        # Non-sensitive session retains configured video/trace behavior; sensitive session disables video & trace snapshots
        prot_corr = (r_corr.response_snapshot or {}).get("evidence_protection") or {}
        assert prot_corr.get("protected_auth_run") is False
        assert prot_corr.get("video_recording_enabled") is True
        assert prot_corr.get("trace_snapshots_enabled") is False
        assert prot_corr.get("sensitive_inputs_masked") is True
        assert prot_corr.get("binary_artifacts_redacted") is False
        corr_artifacts = db.query(EvidenceArtifact).filter(EvidenceArtifact.test_result_id == r_corr.id).all()
        assert any(a.artifact_type == "screenshot" for a in corr_artifacts)
        assert any(a.artifact_type == "video" for a in corr_artifacts)
        assert any(a.artifact_type == "trace" for a in corr_artifacts)

        # Sensitive session policy: trace snapshots disabled & video recording disabled
        prot = (r_sens.response_snapshot or {}).get("evidence_protection") or {}
        assert prot.get("protected_auth_run") is True
        assert prot.get("trace_snapshots_enabled") is False
        assert prot.get("video_recording_enabled") is False
        assert prot.get("sensitive_inputs_masked") is True
        assert prot.get("binary_artifacts_redacted") is False
        sens_artifacts = db.query(EvidenceArtifact).filter(EvidenceArtifact.test_result_id == r_sens.id).all()
        assert any(a.artifact_type == "screenshot" for a in sens_artifacts)
        assert not any(a.artifact_type == "video" for a in sens_artifacts)

        # With the policy switched off every test has a video; trace snapshots stay off for sensitive sessions
        monkeypatch.setattr(settings, "DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS", False)
        video_run = TestRun(
            project_id=project_id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=1,
            created_by=user.id,
        )
        db.add(video_run)
        db.commit()
        FrontendExecutor(db).execute_run(video_run, project, [tc_sens], allow_local=True)
        r_video = db.query(TestResult).filter(TestResult.test_run_id == video_run.id).one()
        prot_video = r_video.response_snapshot["evidence_protection"]
        assert prot_video["video_recording_enabled"] is True and prot_video["trace_snapshots_enabled"] is False
        videos = (
            db.query(EvidenceArtifact)
            .filter(EvidenceArtifact.test_result_id == r_video.id, EvidenceArtifact.artifact_type == "video")
            .all()
        )
        assert len(videos) == 1 and videos[0].size_bytes > 0

        # 4. Report API + Evidence API + Authorization (owner 200, other QA 403, missing 404)
        rep_resp = client.get(f"/api/v1/runs/{run.id}/report")
        assert rep_resp.status_code == 200
        rep_data = rep_resp.json()
        by_tc = {item["test_case_id"]: item for item in rep_data["test_case_results"]}
        ev_counts = by_tc[tc_corr.id]["evidence"]["evidence_counts"]
        assert ev_counts["unique_js_errors"] >= 1
        assert ev_counts["total_js_error_occurrences"] >= ev_counts["unique_js_errors"]
        assert ev_counts["correlated_api_request_count"] >= 1
        assert ev_counts["uncorrelated_api_request_count"] >= 1

        shot_art = (
            db.query(EvidenceArtifact)
            .filter(EvidenceArtifact.test_result_id == r_corr.id, EvidenceArtifact.artifact_type == "screenshot")
            .first()
        )
        assert shot_art is not None
        assert client.get(f"/api/v1/evidence/{shot_art.id}").status_code == 200
        assert client.get("/api/v1/evidence/99999999").status_code == 404

        intruder = User(
            id=777777,
            email="intruder.e2e@webtester.local",
            hashed_password="!",
            full_name="Intruder",
            role="qa",
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: intruder
        try:
            assert client.get(f"/api/v1/evidence/{shot_art.id}").status_code == 403
        finally:
            app.dependency_overrides.pop(get_current_user, None)
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
        server.shutdown()
        server.server_close()


def test_a_refused_style_file_is_a_note_not_a_failure() -> None:
    """beta2 sends a web page instead of its CSS: the page may look wrong, the test's checks still count."""
    from app.automation.playwright_services import AssertionEngine

    style = classify_console_error(
        "Refused to apply style from 'https://qwaiting.com/app.css' because its MIME type ('text/html') is not "
        "a supported stylesheet MIME type, and strict MIME checking is enabled.",
        page_url="https://qwaiting.com/login",
        allowed_domains=["qwaiting.com"],
    )
    assert style["relevance"] == "page_asset_problem"
    AssertionEngine.verify_post_run_checks({}, [style], [])
