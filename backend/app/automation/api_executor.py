import json
import time
from dataclasses import dataclass, replace
from typing import Any, Callable
from urllib.parse import quote, quote_plus

from playwright.sync_api import sync_playwright
from sqlalchemy.orm import Session

from app.automation.api_scenario import (
    ApiCall,
    ApiScenario,
    ApiScenarioError,
    PreparedRequest,
    check_response,
    compile_api_scenario,
    prepare_request,
)
from app.automation.auth_manager import AuthManager, BackendAuthBundle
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
from app.security.redaction import SENSITIVE_KEY_PATTERN, redact_sensitive_data, redact_url
from app.security.target_validation import TargetValidationError, validate_target_url
from app.services.job_lifecycle import complete_run
from app.services.report_generator import ReportGeneratorService


@dataclass(frozen=True)
class ApiResponse:
    status: int
    headers: dict[str, str]
    body: str
    elapsed_ms: int


def _expects_refused_visitor(scenario: ApiScenario) -> bool:
    """One request that should be answered with 401: it is about somebody who is not logged in, so no login goes with it.

    With several requests the login or logout before it matters, and a 403 may be about a user without the right.
    """
    if len(scenario.calls) != 1:
        return False
    expected = {str(code) for code in scenario.calls[0].assertions.get("expected_status_codes") or []}
    return "401" in expected and expected <= {"401", "403"}


class _EvidenceRedactor:
    """Removes the authentication profile's values, and anything named like a secret, from stored evidence."""

    _MIN_LENGTH = 4  # replacing shorter values would garble unrelated text

    def __init__(self, auth: BackendAuthBundle) -> None:
        self.auth = auth
        self.auth_names = {k.lower() for k in auth.headers}
        values = {*auth.headers.values(), *auth.query_params.values(), *auth.cookies.values(), *auth.secrets.values()}
        values |= {v.split(" ", 1)[1] for v in auth.headers.values() if v.startswith(("Bearer ", "Basic "))}
        spellings = {f(str(v)) for v in values for f in (str, quote, quote_plus, lambda t: json.dumps(t)[1:-1])}
        self.values = sorted((v for v in spellings if len(v) >= self._MIN_LENGTH), key=len, reverse=True)

    def _hide(self, text: str) -> str:
        for value in self.values:
            text = text.replace(value, "[REDACTED]")
        return text

    def text(self, text: str) -> str:
        return str(redact_sensitive_data(self._hide(text)))

    def clean(self, value: Any) -> Any:
        """Hide known values only: the surrounding definition is the scenario's own."""
        if isinstance(value, dict):
            return {k: self.clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean(v) for v in value]
        return self._hide(value) if isinstance(value, str) else value

    def request(self, call: ApiCall, base_urls: list[str]) -> dict[str, Any]:
        """What is about to be sent, built without ever holding a secret."""
        hidden = dict.fromkeys(self.auth.secrets, "[REDACTED]")
        params = dict.fromkeys(self.auth.query_params, "[REDACTED]")
        safe = prepare_request(call, base_urls, hidden, auth_params=params)
        headers = {**self.auth.headers, **safe.headers}
        body: Any = None
        if safe.data is not None:
            text = safe.data.decode("utf-8", errors="replace")
            try:
                body = json.loads(text)
            except ValueError:
                body = text
        return {
            "method": safe.method,
            "url": redact_url(safe.url),
            "headers": {
                k: "***REDACTED***"
                if k.lower() in self.auth_names or SENSITIVE_KEY_PATTERN.search(k) or k.lower() in SENSITIVE_KEYS
                else v
                for k, v in headers.items()
            },
            "body": redact_sensitive_data(body),
        }

    def response(self, response: ApiResponse) -> dict[str, Any]:
        try:
            body: Any = json.loads(response.body) if response.body else ""
        except ValueError:
            body = response.body[:2000]
        return {
            "status": response.status,
            "headers": redact_sensitive_data(self.clean(response.headers)),
            "body": redact_sensitive_data(self.clean(body)),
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
        should_continue: Callable[[], bool] | None = None,
    ) -> TestRun:
        """Run the tests in order. should_continue is asked before each one, so a cancelled run stops."""
        enforce_test_execution_policy(
            project, test_cases, confirm_destructive=confirm_destructive
        )

        auth: BackendAuthBundle | None = None
        if auth_profile is not None:
            auth = AuthManager(self.db).build_backend_auth_bundle(
                auth_profile, project, allow_local=allow_local
            )

        if test_run.status not in ("cancelled", "failed"):
            test_run.status = "running"
        test_run.started_at = test_run.started_at or utc_now()
        if finalize_run or not test_run.total_tests:
            test_run.total_tests = len(test_cases)
        self.db.commit()

        passed = 0
        failed = 0
        errors = 0
        base_urls = [u for u in (project.api_base_url, project.base_url) if u]

        with sync_playwright() as p:
            req_ctx = p.request.new_context(extra_http_headers=auth.headers if auth else {})
            visitor_ctx = p.request.new_context()
            try:
                for tc in test_cases:
                    if should_continue is not None and not should_continue():
                        break
                    self.rate_limiter.wait()
                    res_status = self._execute_single_api_test(
                        req_ctx=req_ctx,
                        visitor_ctx=visitor_ctx,
                        test_run=test_run,
                        project=project,
                        test_case=tc,
                        base_urls=base_urls,
                        auth=auth,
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
                visitor_ctx.dispose()

        if finalize_run:
            if complete_run(self.db, test_run, passed=passed, failed=failed, errors=errors):
                ReportGeneratorService(self.db).generate_for_run(test_run)
        else:
            self.db.commit()
            self.db.refresh(test_run)
        return test_run

    def _unmet_dependency(self, test_run: TestRun, scenario: ApiScenario) -> str | None:
        """Why this case cannot count on a case it depends on; None if nothing in this run contradicts it."""
        if not scenario.depends_on:
            return None
        rows = (
            self.db.query(TestResult.status, TestCase.structured_definition)
            .join(TestCase, TestCase.id == TestResult.test_case_id)
            .filter(TestResult.test_run_id == test_run.id)
            .order_by(TestResult.id.asc())
            .all()
        )
        outcomes = {str((definition or {}).get("test_case_id")): status for status, definition in rows}
        for case_id, required in scenario.depends_on:
            accepted = {"passed", "failed"} if required == "COMPLETED" else {"passed"}
            if case_id in outcomes and outcomes[case_id] not in accepted:
                return f"The scenario depends on '{case_id}', which ended as '{outcomes[case_id]}' in this run."
        return None

    def _send(self, req_ctx, request: PreparedRequest, project: Project, *, allow_local: bool) -> ApiResponse:
        validate_target_url(request.url, allowed_domains=project.allowed_domains, allow_local=allow_local)
        kwargs: dict[str, Any] = {} if request.data is None else {"data": request.data}
        t0 = time.monotonic()
        response = req_ctx.fetch(
            request.url,
            method=request.method,
            headers=request.headers,
            timeout=self.limits.step_timeout_ms,
            max_redirects=0,
            **kwargs,
        )
        return ApiResponse(
            status=response.status,
            headers=dict(response.headers),
            body=response.body().decode("utf-8", errors="replace"),
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    def _execute_single_api_test(
        self,
        *,
        req_ctx,
        visitor_ctx,
        test_run: TestRun,
        project: Project,
        test_case: TestCase,
        base_urls: list[str],
        auth: BackendAuthBundle | None,
        allow_local: bool,
    ) -> str:
        """Send the saved request(s), check the responses and store one TestResult, whatever happens."""
        definition = test_case.structured_definition or {}
        auth = auth or BackendAuthBundle(headers={}, query_params={}, cookies={})
        redactor = _EvidenceRedactor(auth)
        steps: list[dict[str, Any]] = []
        snapshot: dict[str, Any] = {}
        redacted_req: dict[str, Any] | None = None
        response: ApiResponse | None = None
        result_status, error_desc = "passed", None
        t0 = time.monotonic()
        try:
            scenario = compile_api_scenario(
                definition,
                available_secrets=auth.secrets,
                authenticated=bool(auth.headers or auth.query_params),
            )
            if _expects_refused_visitor(scenario):
                req_ctx, auth = visitor_ctx, replace(auth, headers={}, query_params={})
                redactor.auth = auth  # it still hides the login's values
            steps = [
                {"step": i, "source": c.source, "method": c.request["method"], "target": redact_url(c.request["path"]),
                 "status": "not_run"}
                for i, c in enumerate(scenario.calls, start=1)
            ]
            if scenario.preconditions:
                # Stated by the scenario but not something a request can check.
                snapshot["scenario_notes"] = {"unverified_preconditions": scenario.preconditions}
            if not scenario.verifies:
                raise ApiScenarioError(
                    "The scenario has no executable assertion about the response, so nothing would show that the "
                    "expected result was reached."
                )
            if not test_case.is_destructive and any(c.request["method"] == "DELETE" for c in scenario.calls):
                raise ApiScenarioError("The scenario sends DELETE, but it is not marked as destructive.")
            unmet = self._unmet_dependency(test_run, scenario)
            if unmet:
                raise ApiScenarioError(unmet)

            for step, call in zip(steps, scenario.calls, strict=True):
                step["status"] = "error"  # until the response has been checked
                if step["step"] > 1:
                    self.rate_limiter.wait()
                response = None
                redacted_req = redactor.request(call, base_urls)
                step["request"] = redacted_req
                request = prepare_request(call, base_urls, auth.secrets, auth_params=auth.query_params)
                response = self._send(req_ctx, request, project, allow_local=allow_local)
                step["response"] = redactor.response(response)
                step["assertions"] = redactor.clean(
                    check_response(
                        call.assertions, status=response.status, headers=response.headers, body=response.body,
                        elapsed_ms=response.elapsed_ms,
                    )
                )
                failures = [a["message"] for a in step["assertions"] if a["status"] == "failed"]
                where = f"{call.source}: " if len(scenario.calls) > 1 else ""
                if failures:
                    step["status"] = "failed"
                    raise AssertionError(where + " ".join(failures))
                if not call.assertions.get("expected_status_codes") and not 200 <= response.status < 300:
                    raise ApiScenarioError(
                        f"{where}The API answered HTTP {response.status}, and the scenario does not say which status "
                        "it expects."
                    )
                step["status"] = "passed"
        except AssertionError as exc:
            result_status, error_desc = "failed", str(exc)
            snapshot.update(
                original_exception="AssertionError", error_code="assertion_failed", failure_category="FAILED"
            )
        except (ApiScenarioError, TargetValidationError) as exc:
            result_status, error_desc = "error", redactor.text(str(exc))
            blocked = isinstance(exc, TargetValidationError)
            snapshot.update(
                original_exception=type(exc).__name__,
                error_code="target_not_allowed" if blocked else "test_definition_error",
                failure_category="BLOCKED",
            )
        except Exception as exc:
            classified = ErrorClassifier.classify(exc)
            result_status = "failed" if classified.category == "FAILED" else "error"
            error_desc = redactor.text(str(exc))
            snapshot.update(
                original_exception=classified.original_type,
                error_code=classified.code,
                failure_category=classified.category,
            )

        if error_desc:
            snapshot["error_message"] = error_desc
            current = next((s for s in steps if s["status"] in ("failed", "error")), None)
            if current is not None:
                current["error"] = error_desc
        if len(steps) == 1:  # already stored as the result's own request and response
            steps[0].pop("request", None)
            steps[0].pop("response", None)
        snapshot["step_results"] = steps
        snapshot["scenario"] = {
            "scenario_id": definition.get("functional_case_id") or definition.get("test_case_id"),
            "capability_id": definition.get("capability_id"),
            "plan_id": definition.get("plan_id"),
        }
        if response is not None:
            snapshot = {**redactor.response(response), **snapshot}
            actual_result = error_desc or f"HTTP {response.status} in {response.elapsed_ms}ms"
        else:
            actual_result = f"Execution error: {error_desc}"

        row = TestResult(
            test_run_id=test_run.id,
            test_case_id=test_case.id,
            status=result_status,
            duration_ms=int((time.monotonic() - t0) * 1000) if response is None or len(steps) > 1 else response.elapsed_ms,
            actual_result=actual_result,
            error_description=error_desc,
            http_status_code=response.status if response else None,
            response_time_ms=response.elapsed_ms if response else None,
            redacted_request=redacted_req,
            response_snapshot=snapshot,
        )
        try:
            self.db.add(row)
            self.db.commit()
        except Exception:
            self.db.rollback()
            return "error"
        return result_status
