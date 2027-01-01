import csv
import io
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from openpyxl import Workbook
from reportlab.platypus import Paragraph, Spacer
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database.base import utc_now
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import BugReport, EvidenceArtifact
from app.models.test_case import TestCase
from app.schemas.reporting import (
    BugAndFailureSectionSchema,
    ConfirmedBugSummarySchema,
    EvidenceCountsSchema,
    ExecutionEvidenceBundleSchema,
    ExecutionReportListItemSchema,
    ExecutionReportResponse,
    ExecutionSummarySchema,
    ExecutionTestCaseResultSchema,
    ExecutionTimingSchema,
    RedactedEvidenceItemSchema,
    SuspectedFailureSummarySchema,
    TestStatisticsSchema,
)
from app.security.redaction import redact_sensitive_data
from app.services.failure_explanation import explain_failure, step_notes, step_outcomes
from app.services.fix_suggester import (
    FIX_SYSTEM_PROMPT,
    attach_fix,
    code_for_ai,
    read_ai_fix,
    suggest_by_rules,
)
from app.services import ai_models
from app.services import pdf_kit as kit
from app.services.run_report_pdf import run_report_pdf
from app.services.test_generator import GeminiClient, ai_is_configured

logger = logging.getLogger(__name__)


def classify_failure(test_case: TestCase, test_result: TestResult) -> str:
    """Deterministically classify a confirmed test failure or execution error."""
    err = (test_result.error_description or "").lower()
    if test_result.status == "error":
        return "execution_error"

    if test_case.module_type == "frontend":
        if test_result.console_errors and "console errors" in err:
            return "console_error"
        if test_result.network_errors and ("5xx" in err or "network" in err):
            return "network_failure"
        if "overflow" in err or "viewport" in err:
            return "responsive_layout_issue"
        return "ui_assertion_failure"

    # Backend classification
    if test_result.http_status_code in (401, 403):
        return "auth_failure"
    if "schema validation failed" in err or "missing expected json keys" in err:
        return "schema_validation_failure"
    if "exceeded limit" in err or "response time" in err:
        return "performance_sla_breach"
    if "expected http status" in err:
        return "status_code_mismatch"
    return "api_assertion_failure"


def fix_text(details: dict[str, Any] | None) -> str:
    """The suggested fix in one paragraph, for the exports. Empty for bugs from before there were suggestions."""
    fix = (details or {}).get("suggested_fix")
    if not isinstance(fix, dict):
        return ""
    steps = [] if fix.get("source") == "ai" else fix.get("steps") or []
    return " ".join([str(fix.get("summary") or ""), *(f"{n}. {step}" for n, step in enumerate(steps, start=1))]).strip()


def fix_places(details: dict[str, Any] | None) -> str:
    fix = (details or {}).get("suggested_fix")
    places = fix.get("places") or [] if isinstance(fix, dict) else []
    return ", ".join(f"{p['file']}:{p['line']}" for p in places)


def _plain_cell(text: str) -> str:
    """Text that Excel does not take for a formula."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@")) else text


class ReportGeneratorService:
    """Generates confirmed bug reports from failed executions, exports PDF/Excel, and provides AI explanations."""

    def __init__(self, db: Session, llm_client: GeminiClient | None = None) -> None:
        self.db = db
        self.llm_client = llm_client or GeminiClient()

    def generate_for_run(self, test_run: TestRun) -> list[BugReport]:
        """Create BugReport entries strictly for failed TestResults in a TestRun.

        A frontend entry is only a possible bug until something proves it, see bug_evidence.

        Execution errors (navigation timeouts, locator/auth blocks, infrastructure
        failures) are intentionally excluded so they are never misclassified as
        confirmed application bugs.
        """
        failed_results = (
            self.db.query(TestResult)
            .filter(
                TestResult.test_run_id == test_run.id,
                TestResult.status == "failed",
            )
            .all()
        )
        if not failed_results:
            return []

        created: list[BugReport] = []
        for res in failed_results:
            if self.classify_result_category(res, has_confirmed_bug=True) in {
                "INFRASTRUCTURE_ERROR",
                "BLOCKED",
                "INCONCLUSIVE",
                "TEST_DEFINITION_ERROR",
            }:
                continue
            existing = (
                self.db.query(BugReport)
                .filter(BugReport.test_result_id == res.id)
                .first()
            )
            if existing is not None:
                created.append(existing)
                continue

            tc = self.db.query(TestCase).filter(TestCase.id == res.test_case_id).first()
            if tc is None or tc.approval_status != "approved":
                # Never classify unapproved or unverified items as confirmed bugs
                continue

            classification = classify_failure(tc, res)
            artifacts = (
                self.db.query(EvidenceArtifact)
                .filter(EvidenceArtifact.test_result_id == res.id)
                .all()
            )
            artifact_map = {a.artifact_type: a for a in artifacts}

            if tc.module_type == "frontend":
                details: dict[str, Any] = {
                    "classification": classification,
                    "confirmed_execution": True,
                    "route": tc.target_identifier,
                    "description": tc.description,
                    "screenshot_artifact_id": artifact_map["screenshot"].id if "screenshot" in artifact_map else None,
                    "video_artifact_id": artifact_map["video"].id if "video" in artifact_map else None,
                    "trace_artifact_id": artifact_map["trace"].id if "trace" in artifact_map else None,
                    "console_errors": res.console_errors or [],
                    "network_errors": res.network_errors or [],
                }
            else:
                req_spec = (tc.structured_definition or {}).get("request") or {}
                assertions = (tc.structured_definition or {}).get("assertions") or {}
                details = {
                    "classification": classification,
                    "confirmed_execution": True,
                    "http_method": req_spec.get("method"),
                    "endpoint": req_spec.get("path") or tc.target_identifier,
                    "request": res.redacted_request,
                    "response": res.response_snapshot,
                    "expected_status_codes": assertions.get("expected_status_codes"),
                    "actual_status_code": res.http_status_code,
                    "validation_failure": res.error_description,
                    "response_time_ms": res.response_time_ms,
                }

            bug = BugReport(
                project_id=test_run.project_id,
                test_result_id=res.id,
                module_type=tc.module_type,
                title=f"[{classification}] {tc.title}"[:255],
                severity=tc.severity,
                route_or_endpoint=tc.target_identifier,
                expected_result=tc.expected_result,
                actual_result=res.actual_result or res.error_description or "Test failed",
                details_json=details,
                status="open",
            )
            attach_fix(self.db, bug, tc)
            self.db.add(bug)
            created.append(bug)

        self.db.commit()
        for b in created:
            self.db.refresh(b)
        return created

    def generate_ai_explanation(self, bug: BugReport) -> BugReport:
        """Generate an advisory AI-assisted explanation for a confirmed bug report without secrets."""
        sanitized_context = {
            "module_type": bug.module_type,
            "severity": bug.severity,
            "classification": bug.details_json.get("classification"),
            "route_or_endpoint": bug.route_or_endpoint,
            "expected_result": bug.expected_result,
            "actual_result": bug.actual_result,
            "console_errors": bug.details_json.get("console_errors"),
            "network_errors": bug.details_json.get("network_errors"),
            "actual_status_code": bug.details_json.get("actual_status_code"),
            "expected_status_codes": bug.details_json.get("expected_status_codes"),
            "validation_failure": bug.details_json.get("validation_failure"),
        }

        files, places, source_code = code_for_ai(self.db, bug)
        suggestion = suggest_by_rules(bug, places)
        explanation_text: str
        if ai_is_configured():
            try:
                prompt = f"EVIDENCE:\n{json.dumps(sanitized_context, indent=2)}"
                if source_code:
                    prompt += f"\n\nSOURCE_CODE:\n{source_code}"
                with ai_models.using(self.db.query(Project.ai_model).filter(Project.id == bug.project_id).scalar()):
                    raw = self.llm_client.generate_json(FIX_SYSTEM_PROMPT, prompt)
                answer, suggestion = read_ai_fix(raw, bug, files, places)
                explanation_text = answer.explanation.strip() or self._deterministic_explanation(bug)
            except Exception:
                logger.warning("AI explanation fallback triggered for bug %s", bug.id, exc_info=True)
                explanation_text = self._deterministic_explanation(bug)
        else:
            explanation_text = self._deterministic_explanation(bug)

        updated_details = dict(bug.details_json)
        updated_details["ai_assisted_explanation"] = explanation_text
        updated_details["suggested_fix"] = suggestion
        bug.details_json = updated_details
        self.db.commit()
        self.db.refresh(bug)
        return bug

    @staticmethod
    def _deterministic_explanation(bug: BugReport) -> str:
        cls = bug.details_json.get("classification", "failure")
        return (
            f"Confirmed {bug.module_type} {cls} on '{bug.route_or_endpoint}'. "
            f"Expected: {bug.expected_result}. Observed: {bug.actual_result}."
        )

    def export_pdf(self, project: Project, reports: list[BugReport]) -> bytes:
        """The bugs of a project as a PDF, the serious ones first."""
        rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        color = {"critical": kit.RED, "high": kit.RED, "medium": kit.AMBER, "low": kit.GREY}
        confirmed = sum(1 for r in reports if r.confirmation)
        story: list[Any] = [
            *kit.title_block("Bug report", project.name, project.base_url),
            kit.figures([
                ("Bugs", len(reports), kit.INK), ("Confirmed", confirmed, kit.RED if confirmed else kit.INK),
                ("Critical or high", sum(1 for r in reports if rank.get(r.severity, 3) < 2), kit.INK),
                ("Still open", sum(1 for r in reports if r.status == "open"), kit.INK),
                ("Resolved", sum(1 for r in reports if r.status == "resolved"), kit.GREEN),
            ]),
        ]
        if not reports:
            story += [*kit.heading("No bugs"), Paragraph("The tests of this project have found no bugs so far.", kit.BODY)]
        for number, rep in enumerate(sorted(reports, key=lambda r: rank.get(r.severity, 3)), start=1):
            badges = [
                kit.Badge(rep.severity.capitalize(), color.get(rep.severity, kit.GREY)),
                kit.Badge("Confirmed" if rep.confirmation else "Possible bug", kit.RED if rep.confirmation else kit.AMBER),
                kit.Badge(rep.status.capitalize(), kit.GREEN if rep.status == "resolved" else kit.GREY),
            ]
            about = [f"Bug {rep.id}", "API" if rep.module_type == "backend" else "Website", rep.route_or_endpoint, kit.when(rep.created_at)]
            proof = [Paragraph(kit.safe(rep.confirmation), kit.BODY), Spacer(1, 5)] if rep.confirmation else []
            story.append(kit.together([
                *kit.item_head(badges, f"{number}. {kit.plain_title(rep.title)}", about), *proof, kit.compared(rep.expected_result, rep.actual_result),
                *kit.fix_box(fix_text(rep.details_json), fix_places(rep.details_json)),
            ]))
        return kit.build(story, title="Bug report", footer=f"{project.name}  ·  created {kit.when(utc_now())}")

    def export_excel(self, project: Project, reports: list[BugReport]) -> bytes:
        """Render project bug reports as an Excel (.xlsx) workbook."""
        wb = Workbook()
        ws = wb.active
        ws.title = "Bug Reports"
        ws.append(
            [
                "ID",
                "Module",
                "Severity",
                "Status",
                "Confirmed",
                "Classification",
                "Title",
                "Route / Endpoint",
                "Expected Result",
                "Actual Result",
                "Created At",
                "Suggested Fix",
                "Where In The Code",
            ]
        )
        for rep in reports:
            ws.append(
                [
                    rep.id,
                    rep.module_type,
                    rep.severity,
                    rep.status,
                    rep.confirmation or "No, possible bug",
                    rep.details_json.get("classification", ""),
                    rep.title,
                    rep.route_or_endpoint,
                    rep.expected_result,
                    rep.actual_result,
                    rep.created_at.isoformat(),
                    _plain_cell(fix_text(rep.details_json)),
                    _plain_cell(fix_places(rep.details_json)),
                ]
            )

        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)
        return buffer.getvalue()

    @staticmethod
    def _compute_timing_breakdown(
        test_run: TestRun, results: list[TestResult]
    ) -> ExecutionTimingSchema:
        queue_wait_ms: int | None = None
        if test_run.created_at and test_run.started_at:
            queue_wait_ms = max(
                0, int((test_run.started_at - test_run.created_at).total_seconds() * 1000)
            )

        overall_ms: int | None = None
        if test_run.started_at and test_run.finished_at:
            overall_ms = max(
                0, int((test_run.finished_at - test_run.started_at).total_seconds() * 1000)
            )

        durations = [r.duration_ms for r in results if r.duration_ms is not None]
        sum_test_ms: int | None = sum(durations) if durations else None

        overhead_ms: int | None = None
        if overall_ms is not None and sum_test_ms is not None:
            overhead_ms = overall_ms - sum_test_ms

        return ExecutionTimingSchema(
            queue_wait_ms=queue_wait_ms,
            overall_execution_duration_ms=overall_ms,
            sum_test_durations_ms=sum_test_ms,
            browser_and_overhead_ms=overhead_ms,
        )

    @staticmethod
    def classify_result_category(
        res: TestResult, *, has_confirmed_bug: bool
    ) -> str:
        """Classify a TestResult into a precise QA outcome category."""
        status_val = (res.status or "").lower()
        if status_val == "passed":
            return "PASSED"
        if status_val == "skipped":
            return "SKIPPED"
        if status_val == "failed":
            snap = res.response_snapshot if isinstance(res.response_snapshot, dict) else {}
            explicit_cat = str(snap.get("failure_category") or "").upper()
            if explicit_cat in {"INFRASTRUCTURE_ERROR", "BLOCKED", "INCONCLUSIVE", "TEST_DEFINITION_ERROR"}:
                return explicit_cat
            js_impact = snap.get("js_impact") if isinstance(snap.get("js_impact"), dict) else {}
            if snap.get("error_code") == "application_javascript_error" and js_impact.get("classification") == "INCONCLUSIVE":
                return "INCONCLUSIVE"
            return "CONFIRMED_BUG" if has_confirmed_bug else "SUSPECTED_FAILURE"
        if status_val == "error":
            snap = res.response_snapshot if isinstance(res.response_snapshot, dict) else {}
            error_code = str(snap.get("error_code") or "").lower()
            if error_code == "test_definition_error":
                return "TEST_DEFINITION_ERROR"
            explicit_cat = str(snap.get("failure_category") or "").upper()
            if explicit_cat in {"INFRASTRUCTURE_ERROR", "BLOCKED", "INCONCLUSIVE", "TEST_DEFINITION_ERROR"}:
                return explicit_cat
            if error_code == "browser_infrastructure_failure":
                return "INFRASTRUCTURE_ERROR"
            if error_code == "inconclusive_error":
                return "INCONCLUSIVE"
            text = f"{res.error_description or ''} {res.actual_result or ''}".lower()
            infra_markers = (
                "browser has been closed",
                "target page, context or browser",
                "executable doesn't exist",
                "econnrefused",
                "err_connection_refused",
                "err_name_not_resolved",
                "net::err_",
                "worker crashed",
                "celery",
                "infrastructure",
                "broken pipe",
                "connection reset",
                "failed to launch",
            )
            if any(m in text for m in infra_markers):
                return "INFRASTRUCTURE_ERROR"
            blocked_markers = (
                "timeout",
                "page.goto",
                "waiting for",
                "waiting until",
                "locator",
                "strict mode violation",
                "authentication",
                "unauthorized",
                "401",
                "403",
                "navigation",
                "blocked",
                "environment",
            )
            if any(m in text for m in blocked_markers):
                return "BLOCKED"
            return "INCONCLUSIVE"
        return "INCONCLUSIVE"

    @staticmethod
    def _extract_relevant_action(tc: TestCase | None, res: TestResult) -> str | None:
        err = res.error_description or ""
        match = re.search(
            r"\b(Page\.\w+|Locator\.\w+|Frame\.\w+|APIRequestContext\.\w+|BrowserContext\.\w+)\b",
            err,
        )
        if match:
            return match.group(1)
        defn = (tc.structured_definition if tc else None) or {}
        steps = defn.get("steps")
        if isinstance(steps, list) and steps:
            first = steps[0]
            if isinstance(first, dict) and first.get("action"):
                return str(first["action"])
        req = defn.get("request")
        if isinstance(req, dict) and req.get("method"):
            return f"{req.get('method')} {req.get('path') or req.get('url') or ''}".strip()
        return None

    @staticmethod
    def _compute_run_duration_ms(
        test_run: TestRun, results: list[TestResult]
    ) -> int | None:
        if test_run.started_at and test_run.finished_at:
            delta_ms = int((test_run.finished_at - test_run.started_at).total_seconds() * 1000)
            return max(0, delta_ms)
        durations = [r.duration_ms for r in results if r.duration_ms is not None]
        if durations:
            return sum(durations)
        return None

    @staticmethod
    def _compute_overall_status(test_run: TestRun, results: list[TestResult]) -> str:
        executed = len(results)
        planned = test_run.total_tests or 0
        if test_run.status == "cancelled" and executed > 0:
            return "partially_completed"
        if test_run.status == "completed" and planned > 0 and 0 < executed < planned:
            return "partially_completed"
        return test_run.status

    @staticmethod
    def _map_result_status(status_val: str, failure_category: str | None = None) -> str:
        if status_val == "error":
            if failure_category == "INCONCLUSIVE":
                return "inconclusive"
            if failure_category == "INFRASTRUCTURE_ERROR":
                return "error"
            return "blocked"
        return status_val

    @staticmethod
    def _derive_separated_statuses(
        res: TestResult,
        *,
        test_run: TestRun,
        failure_category: str,
    ) -> tuple[str, str, str | None]:
        """Return (execution_state, functional_outcome, bug_classification) cleanly separated."""
        snap = res.response_snapshot if isinstance(res.response_snapshot, dict) else {}

        # 1. Execution state
        explicit_exec = str(snap.get("execution_state") or "").upper()
        if explicit_exec in {"QUEUED", "RUNNING", "COMPLETED", "CANCELLED", "EXECUTION_ERROR"}:
            execution_state = explicit_exec
        elif failure_category == "INFRASTRUCTURE_ERROR":
            execution_state = "EXECUTION_ERROR"
        elif (test_run.status or "").lower() == "cancelled" and res.status == "skipped":
            execution_state = "CANCELLED"
        else:
            execution_state = "COMPLETED"

        # 2. Functional outcome
        explicit_func = str(snap.get("functional_outcome") or "").upper()
        if explicit_func in {"PASSED", "FAILED", "PASSED_WITH_WARNINGS", "INCONCLUSIVE"}:
            functional_outcome = explicit_func
        elif res.status == "passed":
            has_fp_js = any(
                isinstance(e, dict)
                and e.get("source") == "first_party"
                and e.get("relevance") == "blocking_app_error"
                for e in (res.console_errors or [])
            )
            functional_outcome = "PASSED_WITH_WARNINGS" if has_fp_js else "PASSED"
        elif res.status == "failed":
            functional_outcome = "FAILED"
        else:
            functional_outcome = "INCONCLUSIVE"

        # 3. Bug classification
        if functional_outcome == "PASSED":
            bug_classification: str | None = None
        elif functional_outcome == "PASSED_WITH_WARNINGS":
            bug_classification = "INCONCLUSIVE"
        elif failure_category == "CONFIRMED_BUG":
            bug_classification = "CONFIRMED_BUG"
        elif failure_category == "SUSPECTED_FAILURE":
            bug_classification = "POTENTIAL_BUG"
        elif failure_category in {
            "BLOCKED",
            "INFRASTRUCTURE_ERROR",
            "TEST_DEFINITION_ERROR",
            "INCONCLUSIVE",
        }:
            bug_classification = failure_category
        else:
            bug_classification = "INCONCLUSIVE"

        return execution_state, functional_outcome, bug_classification

    def build_execution_report(
        self,
        test_run: TestRun,
        project: Project,
        *,
        ensure_bugs: bool = False,
    ) -> ExecutionReportResponse:
        """Assemble a complete, redacted execution report directly from MySQL execution records."""
        if ensure_bugs:
            self.generate_for_run(test_run)

        results = (
            self.db.query(TestResult)
            .options(joinedload(TestResult.artifacts), joinedload(TestResult.bug_report))
            .filter(TestResult.test_run_id == test_run.id)
            .order_by(TestResult.id.asc())
            .all()
        )
        tc_ids = {r.test_case_id for r in results}
        test_cases_by_id: dict[int, TestCase] = {}
        if tc_ids:
            for tc in self.db.query(TestCase).filter(TestCase.id.in_(tc_ids)).all():
                test_cases_by_id[tc.id] = tc

        executed_count = len(results)
        total_cases = max(test_run.total_tests or 0, executed_count)
        passed_count = sum(1 for r in results if r.status == "passed")
        failed_count = sum(1 for r in results if r.status == "failed")
        skipped_count = sum(1 for r in results if r.status == "skipped")

        timing = self._compute_timing_breakdown(test_run, results)
        summary = ExecutionSummarySchema(
            execution_id=test_run.id,
            project_id=project.id,
            project_name=project.name,
            website_url=project.base_url if test_run.module_type == "frontend" else (project.api_base_url or project.base_url),
            environment=project.environment_type,
            execution_type=test_run.module_type,
            queued_at=test_run.created_at,
            start_time=test_run.started_at,
            end_time=test_run.finished_at,
            total_duration_ms=self._compute_run_duration_ms(test_run, results),
            overall_status=self._compute_overall_status(test_run, results),
            timing=timing,
        )

        case_items: list[ExecutionTestCaseResultSchema] = []
        failed_case_items: list[ExecutionTestCaseResultSchema] = []
        confirmed_bugs: list[ConfirmedBugSummarySchema] = []
        suspected_failures: list[SuspectedFailureSummarySchema] = []
        passed_outcome_count = 0
        passed_with_warnings_count = 0
        failed_outcome_count = 0
        skipped_outcome_count = 0
        blocked_count = 0
        infra_error_count = 0
        inconclusive_result_count = 0

        for res in results:
            tc = test_cases_by_id.get(res.test_case_id)
            defn = (tc.structured_definition if tc else None) or {}
            has_confirmed_bug = (
                res.status == "failed" and res.bug_report is not None and res.bug_report.confirmation is not None
            )
            failure_category = self.classify_result_category(
                res, has_confirmed_bug=has_confirmed_bug
            )
            execution_state, functional_outcome, bug_classification = self._derive_separated_statuses(
                res, test_run=test_run, failure_category=failure_category
            )
            mapped_status = (
                "passed_with_warnings"
                if functional_outcome == "PASSED_WITH_WARNINGS"
                else self._map_result_status(res.status, failure_category)
            )
            if functional_outcome == "PASSED":
                passed_outcome_count += 1
            elif functional_outcome == "PASSED_WITH_WARNINGS":
                passed_with_warnings_count += 1
            elif functional_outcome == "FAILED":
                failed_outcome_count += 1
            elif res.status == "skipped":
                skipped_outcome_count += 1

            if bug_classification == "BLOCKED":
                blocked_count += 1
            elif bug_classification == "INFRASTRUCTURE_ERROR":
                infra_error_count += 1
            elif (
                bug_classification == "INCONCLUSIVE"
                and functional_outcome != "PASSED_WITH_WARNINGS"
                and res.status != "skipped"
            ):
                inconclusive_result_count += 1

            screenshots: list[RedactedEvidenceItemSchema] = []
            videos: list[RedactedEvidenceItemSchema] = []
            traces: list[RedactedEvidenceItemSchema] = []
            for art in res.artifacts:
                item = RedactedEvidenceItemSchema(
                    id=art.id,
                    artifact_type=art.artifact_type,
                    file_path=art.file_path,
                    mime_type=art.mime_type,
                    size_bytes=art.size_bytes,
                    download_url=f"/api/v1/evidence/{art.id}",
                    created_at=art.created_at,
                )
                if art.artifact_type == "screenshot":
                    screenshots.append(item)
                elif art.artifact_type == "video":
                    videos.append(item)
                elif art.artifact_type == "trace":
                    traces.append(item)

            from app.automation.telemetry import compute_evidence_counts

            redacted_console_logs = redact_sensitive_data(res.console_errors or [])
            redacted_network_errs = redact_sensitive_data(res.network_errors or [])
            redacted_api_req = redact_sensitive_data(res.redacted_request)
            redacted_api_resp = redact_sensitive_data(res.response_snapshot)
            captured_reqs = (
                redacted_api_req.get("captured_requests", [])
                if isinstance(redacted_api_req, dict)
                else []
            )
            counts_dict = compute_evidence_counts(redacted_console_logs, captured_reqs)

            evidence = ExecutionEvidenceBundleSchema(
                screenshots=screenshots,
                videos=videos,
                traces=traces,
                console_logs=redacted_console_logs,
                network_errors=redacted_network_errs,
                api_request=redacted_api_req,
                api_response=redacted_api_resp,
                evidence_counts=EvidenceCountsSchema(**counts_dict),
            )

            raw_steps = defn.get("steps")
            if isinstance(raw_steps, list):
                steps = [redact_sensitive_data(s) for s in raw_steps if isinstance(s, dict)]
            elif isinstance(defn.get("request"), dict):
                steps = [redact_sensitive_data(defn["request"])]
            else:
                steps = []

            ended_at = res.executed_at
            started_at = (
                res.executed_at - timedelta(milliseconds=res.duration_ms)
                if (res.executed_at is not None and res.duration_ms is not None)
                else None
            )
            preconditions = [str(p) for p in (defn.get("preconditions") or [])]
            snap = res.response_snapshot if isinstance(res.response_snapshot, dict) else {}
            js_impact = snap.get("js_impact") if isinstance(snap.get("js_impact"), dict) else {}
            repro_count = js_impact.get("reproduction_count")
            if repro_count is None and res.console_errors:
                repro_count = sum(
                    int(e.get("occurrences") or 1)
                    for e in res.console_errors
                    if isinstance(e, dict) and e.get("source") == "first_party"
                ) or None
            explanation = explain_failure(res, tc)
            case_item = ExecutionTestCaseResultSchema(
                test_result_id=res.id,
                test_case_id=res.test_case_id,
                test_code=defn.get("test_case_id"),
                test_title=tc.title if tc else f"Test Case #{res.test_case_id}",
                test_description=tc.description if tc else None,
                test_type=tc.module_type if tc else test_run.module_type,
                priority=defn.get("priority"),
                execution_status=mapped_status,
                execution_state=execution_state,
                functional_outcome=functional_outcome,
                bug_classification=bug_classification,
                failure_category=failure_category,
                error_code=snap.get("error_code"),
                original_exception=snap.get("original_exception"),
                confidence="low" if failure_category == "SUSPECTED_FAILURE" else js_impact.get("confidence"),
                classification_evidence=(
                    "Only a check of the test failed. No server error or script error of the website was seen."
                    if failure_category == "SUSPECTED_FAILURE" and js_impact
                    else js_impact.get("evidence_summary")
                ),
                reproduction_count=repro_count,
                timing_breakdown=snap.get("timing_breakdown"),
                failed_action=snap.get("failed_action"),
                failed_selector=snap.get("failed_selector"),
                relevant_action=self._extract_relevant_action(tc, res),
                started_at=started_at,
                ended_at=ended_at,
                preconditions=preconditions,
                test_steps=steps,
                step_outcomes=step_outcomes(steps, snap),
                step_notes=step_notes(steps, snap),
                expected_result=tc.expected_result if tc else "",
                actual_result=res.actual_result,
                error_message=res.error_description,
                explanation=explanation,
                execution_duration_ms=res.duration_ms,
                related_target=tc.target_identifier if tc else "",
                screenshot_references=[s.download_url for s in screenshots],
                video_reference=videos[0].download_url if videos else None,
                trace_reference=traces[0].download_url if traces else None,
                evidence=evidence,
            )
            case_items.append(case_item)

            if res.status in ("failed", "error"):
                failed_case_items.append(case_item)
                if has_confirmed_bug and res.bug_report is not None:
                    bug = res.bug_report
                    confirmed_bugs.append(
                        ConfirmedBugSummarySchema(
                            bug_id=bug.id,
                            test_result_id=res.id,
                            test_case_id=res.test_case_id,
                            title=bug.title,
                            severity=bug.severity,
                            classification=(bug.details_json or {}).get("classification"),
                            description=tc.description if tc else None,
                            expected_behavior=bug.expected_result,
                            actual_behavior=bug.actual_result,
                            failure_reason=res.error_description,
                            explanation=explanation,
                            suggested_fix=fix_text(bug.details_json) or None,
                            code_places=fix_places(bug.details_json) or None,
                            related_target=bug.route_or_endpoint,
                            status=bug.status,
                        )
                    )
                elif failure_category == "SUSPECTED_FAILURE":
                    suspected_failures.append(
                        SuspectedFailureSummarySchema(
                            test_result_id=res.id,
                            test_case_id=res.test_case_id,
                            test_title=case_item.test_title,
                            execution_status=mapped_status,
                            expected_behavior=case_item.expected_result,
                            actual_behavior=res.actual_result,
                            failure_reason=res.error_description,
                            explanation=explanation,
                            related_target=case_item.related_target,
                            note="Possible bug: a check of the test failed, but nothing proves that the website is at fault. Look at the video.",
                        )
                    )

        inconclusive_count = max(0, total_cases - executed_count) + inconclusive_result_count
        pass_pct = round((passed_outcome_count / total_cases) * 100.0, 2) if total_cases > 0 else 0.0
        warn_pct = round((passed_with_warnings_count / total_cases) * 100.0, 2) if total_cases > 0 else 0.0
        fail_pct = round((failed_outcome_count / total_cases) * 100.0, 2) if total_cases > 0 else 0.0
        statistics = TestStatisticsSchema(
            total_test_cases=total_cases,
            executed_test_cases=executed_count,
            passed_tests=passed_outcome_count,
            passed_with_warnings_tests=passed_with_warnings_count,
            failed_tests=failed_outcome_count,
            blocked_tests=blocked_count,
            skipped_tests=skipped_outcome_count,
            inconclusive_tests=inconclusive_count,
            infrastructure_errors=infra_error_count,
            confirmed_bugs=len(confirmed_bugs),
            suspected_failures=len(suspected_failures),
            pass_percentage=pass_pct,
            warning_percentage=warn_pct,
            failure_percentage=fail_pct,
        )

        return ExecutionReportResponse(
            summary=summary,
            statistics=statistics,
            test_case_results=case_items,
            bugs_and_failures=BugAndFailureSectionSchema(
                failed_test_cases=failed_case_items,
                confirmed_bugs=confirmed_bugs,
                suspected_failures=suspected_failures,
            ),
            generated_at=utc_now(),
        )

    def list_execution_reports(
        self,
        project: Project,
        *,
        status_filter: str | None = None,
        execution_type: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> list[ExecutionReportListItemSchema]:
        """List execution report summaries for a project with optional filters."""
        query = (
            self.db.query(TestRun)
            .options(joinedload(TestRun.results).joinedload(TestResult.bug_report))
            .filter(TestRun.project_id == project.id)
        )
        if execution_type:
            query = query.filter(TestRun.module_type == execution_type.lower())
        if date_from:
            query = query.filter(TestRun.created_at >= date_from)
        if date_to:
            query = query.filter(TestRun.created_at <= date_to)

        runs = query.order_by(TestRun.id.desc()).all()
        items: list[ExecutionReportListItemSchema] = []
        for run in runs:
            results = list(run.results)
            overall_status = self._compute_overall_status(run, results)
            if status_filter and overall_status.lower() != status_filter.lower():
                continue
            total_cases = max(run.total_tests or 0, len(results))
            passed_count = sum(1 for r in results if r.status == "passed")
            failed_count = sum(1 for r in results if r.status == "failed")
            blocked_count = sum(
                1
                for r in results
                if self.classify_result_category(r, has_confirmed_bug=r.bug_report is not None) == "BLOCKED"
            )
            pass_pct = round((passed_count / total_cases) * 100.0, 2) if total_cases > 0 else 0.0
            bugs_count = sum(1 for r in results if r.bug_report is not None and r.bug_report.confirmation is not None)
            items.append(
                ExecutionReportListItemSchema(
                    execution_id=run.id,
                    project_id=project.id,
                    project_name=project.name,
                    execution_type=run.module_type,
                    overall_status=overall_status,
                    total_test_cases=total_cases,
                    passed_tests=passed_count,
                    failed_tests=failed_count,
                    blocked_tests=blocked_count,
                    pass_percentage=pass_pct,
                    confirmed_bugs_count=bugs_count,
                    start_time=run.started_at,
                    end_time=run.finished_at,
                    total_duration_ms=self._compute_run_duration_ms(run, results),
                )
            )
        return items

    def export_execution_report_pdf(self, report: ExecutionReportResponse) -> bytes:
        return run_report_pdf(report)

    def export_execution_report_csv(self, report: ExecutionReportResponse) -> bytes:
        """Render an ExecutionReportResponse as a UTF-8 CSV document."""
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Execution ID",
                "Project",
                "Environment",
                "Execution Type",
                "Overall Status",
                "Test Result ID",
                "Test Case ID",
                "Test Code",
                "Test Title",
                "Priority",
                "Execution Status",
                "Duration (ms)",
                "Related Target",
                "Expected Result",
                "Actual Result",
                "Error Message",
                "Screenshots Count",
                "Videos Count",
                "Traces Count",
            ]
        )
        s = report.summary
        if not report.test_case_results:
            writer.writerow(
                [
                    s.execution_id,
                    s.project_name,
                    s.environment,
                    s.execution_type,
                    s.overall_status,
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    s.total_duration_ms if s.total_duration_ms is not None else "",
                    s.website_url,
                    "",
                    "",
                    "",
                    0,
                    0,
                    0,
                ]
            )
        else:
            for tc in report.test_case_results:
                writer.writerow(
                    [
                        s.execution_id,
                        s.project_name,
                        s.environment,
                        s.execution_type,
                        s.overall_status,
                        tc.test_result_id,
                        tc.test_case_id,
                        tc.test_code or "",
                        tc.test_title,
                        tc.priority or "",
                        tc.execution_status,
                        tc.execution_duration_ms if tc.execution_duration_ms is not None else "",
                        tc.related_target,
                        tc.expected_result,
                        tc.actual_result or "",
                        tc.error_message or "",
                        len(tc.evidence.screenshots),
                        len(tc.evidence.videos),
                        len(tc.evidence.traces),
                    ]
                )
        return output.getvalue().encode("utf-8")
