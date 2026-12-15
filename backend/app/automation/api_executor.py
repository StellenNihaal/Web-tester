import json
import time
from typing import Any
from urllib.parse import urlencode, urljoin

import jsonschema
from playwright.sync_api import sync_playwright
from sqlalchemy.orm import Session

from app.automation.auth_manager import AuthManager
from app.automation.playwright_services import ErrorClassifier
from app.database.base import utc_now
from app.models.auth_profile import AuthProfile
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.security.credential_vault import SENSITIVE_KEYS
from app.security.execution_policy import (
    DomainRateLimiter,
    ExecutionLimits,
    enforce_test_execution_policy,
)
from app.security.target_validation import validate_target_url
from app.services.report_generator import ReportGeneratorService

API_ACTION_REGISTRY = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}


def _redact_request_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        k: ("***REDACTED***" if k.lower() in SENSITIVE_KEYS else v)
        for k, v in headers.items()
    }


class ApiExecutor:
    """Executes approved backend API test cases via Playwright APIRequestContext."""

    def __init__(self, db: Session, limits: ExecutionLimits | None = None) -> None:
        self.db = db
        self.limits = limits or ExecutionLimits()
        self.rate_limiter = DomainRateLimiter(max_rps=self.limits.max_requests_per_second)

    def execute_run(
        self,
        test_run: TestRun,
        project: Project,
        test_cases: list[TestCase],
        *,
        auth_profile: AuthProfile | None = None,
        confirm_destructive: bool = False,
        allow_local: bool = False,
        finalize_run: bool = True,
    ) -> TestRun:
        enforce_test_execution_policy(
            project, test_cases, confirm_destructive=confirm_destructive
        )

        auth_headers: dict[str, str] = {}
        auth_params: dict[str, str] = {}
        if auth_profile is not None:
            bundle = AuthManager(self.db).build_backend_auth_bundle(
                auth_profile, project, allow_local=allow_local
            )
            auth_headers = bundle.headers
            auth_params = bundle.query_params

        test_run.status = "running"
        test_run.started_at = test_run.started_at or utc_now()
        if finalize_run or not test_run.total_tests:
            test_run.total_tests = len(test_cases)
        self.db.commit()

        passed = 0
        failed = 0
        errors = 0
        base_api_url = (project.api_base_url or project.base_url).rstrip("/")

        with sync_playwright() as p:
            req_ctx = p.request.new_context(extra_http_headers=auth_headers)
            try:
                for tc in test_cases:
                    self.rate_limiter.wait()
                    res_status = self._execute_single_api_test(
                        req_ctx=req_ctx,
                        test_run=test_run,
                        project=project,
                        test_case=tc,
                        base_api_url=base_api_url,
                        auth_headers=auth_headers,
                        auth_params=auth_params,
                        allow_local=allow_local,
                    )
                    if res_status == "passed":
                        passed += 1
                    elif res_status == "failed":
                        failed += 1
                    else:
                        errors += 1
            finally:
                req_ctx.dispose()

        if finalize_run:
            test_run.passed_tests = passed
            test_run.failed_tests = failed
            test_run.error_tests = errors
            test_run.status = "completed"
            test_run.finished_at = utc_now()
            self.db.commit()
            self.db.refresh(test_run)
            ReportGeneratorService(self.db).generate_for_run(test_run)
        else:
            self.db.commit()
            self.db.refresh(test_run)
        return test_run

    def _execute_single_api_test(
        self,
        *,
        req_ctx,
        test_run: TestRun,
        project: Project,
        test_case: TestCase,
        base_api_url: str,
        auth_headers: dict[str, str],
        auth_params: dict[str, str],
        allow_local: bool,
    ) -> str:
        definition = test_case.structured_definition
        req_spec = definition.get("request") or {}
        assertions = definition.get("assertions") or {}

        method = str(req_spec.get("method", "GET")).upper()
        if method not in API_ACTION_REGISTRY:
            raise ValueError(f"Unsupported HTTP method '{method}' in controlled API registry.")

        path = str(req_spec.get("path", "/"))
        full_url = urljoin(base_api_url + "/", path.lstrip("/"))
        query_params = dict(auth_params)
        query_params.update(req_spec.get("query_params") or {})
        if query_params:
            sep = "&" if "?" in full_url else "?"
            full_url = f"{full_url}{sep}{urlencode(query_params)}"

        validate_target_url(full_url, allowed_domains=project.allowed_domains, allow_local=allow_local)

        req_headers = dict(req_spec.get("headers") or {})
        merged_headers = {**auth_headers, **req_headers}
        body = req_spec.get("body")

        redacted_req = {
            "method": method,
            "url": full_url,
            "headers": _redact_request_headers(merged_headers),
            "body": body,
        }

        status_code: int | None = None
        response_time_ms: int | None = None
        resp_snapshot: dict[str, Any] | None = None
        result_status = "passed"
        error_desc: str | None = None
        actual_result = "API assertions passed."

        t0 = time.monotonic()
        try:
            fetch_kwargs: dict[str, Any] = {
                "method": method,
                "headers": req_headers,
                "timeout": self.limits.step_timeout_ms,
                "max_redirects": 0,
            }
            if body is not None:
                fetch_kwargs["data"] = body

            response = req_ctx.fetch(full_url, **fetch_kwargs)
            response_time_ms = int((time.monotonic() - t0) * 1000)
            status_code = response.status

            raw_body = response.text()
            parsed_json: Any = None
            try:
                parsed_json = json.loads(raw_body) if raw_body else None
            except json.JSONDecodeError:
                parsed_json = None

            resp_snapshot = {
                "status": status_code,
                "headers": dict(response.headers),
                "body": parsed_json if parsed_json is not None else raw_body[:2000],
            }

            expected_codes = assertions.get("expected_status_codes") or [200]
            if status_code not in expected_codes:
                raise AssertionError(
                    f"Expected HTTP status in {expected_codes}, got {status_code}."
                )

            max_ms = assertions.get("max_response_time_ms")
            if max_ms is not None and response_time_ms > int(max_ms):
                raise AssertionError(
                    f"Response time {response_time_ms}ms exceeded limit {max_ms}ms."
                )

            expected_ct = assertions.get("expected_content_type")
            if expected_ct:
                actual_ct = response.headers.get("content-type", "")
                if expected_ct.lower() not in actual_ct.lower():
                    raise AssertionError(
                        f"Expected Content-Type '{expected_ct}', got '{actual_ct}'."
                    )

            required_keys = assertions.get("required_json_keys") or []
            if required_keys:
                if not isinstance(parsed_json, dict):
                    raise AssertionError("Expected JSON object response to validate required keys.")
                missing_keys = [k for k in required_keys if k not in parsed_json]
                if missing_keys:
                    raise AssertionError(f"Missing expected JSON keys: {missing_keys}")

            json_schema = assertions.get("json_schema")
            if json_schema:
                if parsed_json is None:
                    raise AssertionError("Expected valid JSON response for schema validation.")
                try:
                    jsonschema.validate(instance=parsed_json, schema=json_schema)
                except jsonschema.ValidationError as exc:
                    raise AssertionError(f"Response JSON schema validation failed: {exc.message}") from exc

            actual_result = f"HTTP {status_code} in {response_time_ms}ms"
        except AssertionError as exc:
            classified = ErrorClassifier.classify(exc)
            result_status = "failed"
            error_desc = str(exc)
            actual_result = str(exc)
            snap = dict(resp_snapshot) if isinstance(resp_snapshot, dict) else {}
            snap.update(
                {
                    "original_exception": classified.original_type,
                    "error_code": classified.code,
                    "failure_category": classified.category,
                    "error_message": error_desc,
                }
            )
            resp_snapshot = snap
        except Exception as exc:
            classified = ErrorClassifier.classify(exc)
            result_status = "failed" if classified.category == "FAILED" else "error"
            error_desc = str(exc)
            actual_result = str(exc) if classified.category == "FAILED" else f"Execution error: {exc}"
            snap = dict(resp_snapshot) if isinstance(resp_snapshot, dict) else {}
            snap.update(
                {
                    "original_exception": classified.original_type,
                    "error_code": classified.code,
                    "failure_category": classified.category,
                    "error_message": error_desc,
                }
            )
            resp_snapshot = snap

        row = TestResult(
            test_run_id=test_run.id,
            test_case_id=test_case.id,
            status=result_status,
            duration_ms=response_time_ms,
            actual_result=actual_result,
            error_description=error_desc,
            http_status_code=status_code,
            response_time_ms=response_time_ms,
            redacted_request=redacted_req,
            response_snapshot=resp_snapshot,
        )
        try:
            self.db.add(row)
            self.db.commit()
        except Exception:
            self.db.rollback()
            return "error"
        return result_status
