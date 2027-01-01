"""The PDF files: they must be made from any data, tell each problem once and give no secrets away."""
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from reportlab.platypus import Flowable, KeepTogether, Paragraph, Table

from app.config import settings
from app.schemas.reporting import (
    BugAndFailureSectionSchema, ConfirmedBugSummarySchema, ExecutionEvidenceBundleSchema, ExecutionReportResponse, ExecutionSummarySchema,
    ExecutionTestCaseResultSchema, RedactedEvidenceItemSchema, TestStatisticsSchema,
)
from app.services import pdf_kit as kit
from app.services.evidence_files import stored_file
from app.services.failure_explanation import describe_step
from app.services.run_report_pdf import run_report_pdf

NOW = datetime(2027, 1, 1, 9, 5)


def _case(number: int, status: str = "failed", category: str = "SUSPECTED_FAILURE", steps: int = 3, shot: str | None = None, **more: Any) -> ExecutionTestCaseResultSchema:
    shots = [RedactedEvidenceItemSchema(id=1, artifact_type="screenshot", file_path=shot, mime_type="image/png", size_bytes=1, download_url="/x", created_at=NOW)] if shot else []
    return ExecutionTestCaseResultSchema(**{
        "test_result_id": number, "test_case_id": number, "test_code": f"FE-{number:03}", "test_title": f"[FE-{number:03}] Saves the form {number}", "test_type": "frontend",
        "execution_status": status, "failure_category": category, "preconditions": [], "expected_result": "It is saved", "actual_result": "It is not saved", "related_target": "/form",
        "test_steps": [{"action": "click", "accessible_name": f"Button {n}"} for n in range(steps)], "step_outcomes": (["passed"] * steps)[:-1] + ["failed"], "execution_duration_ms": 61_000,
        "evidence": ExecutionEvidenceBundleSchema(screenshots=shots, videos=[], traces=[], console_logs=[], network_errors=[]), **more,
    })


def _report(cases: list[ExecutionTestCaseResultSchema], bugs: list[ConfirmedBugSummarySchema] | None = None, *, planned: int | None = None, **numbers: int) -> ExecutionReportResponse:
    total = planned if planned is not None else len(cases)
    numbers = {"passed_tests": 0, "failed_tests": 0, "blocked_tests": 0, "skipped_tests": 0, "inconclusive_tests": 0, **numbers}
    return ExecutionReportResponse(
        summary=ExecutionSummarySchema(
            execution_id=7, project_id=1, project_name="Tea & Coffee <shop>", website_url="https://shop.example.com", environment="staging", execution_type="frontend",
            start_time=NOW, total_duration_ms=3_725_000, overall_status="completed",
        ),
        statistics=TestStatisticsSchema(total_test_cases=total, executed_test_cases=len(cases), confirmed_bugs=len(bugs or []), pass_percentage=0, failure_percentage=0, **numbers),
        test_case_results=cases,
        bugs_and_failures=BugAndFailureSectionSchema(failed_test_cases=[c for c in cases if c.execution_status != "passed"], confirmed_bugs=bugs or [], suspected_failures=[]),
        generated_at=NOW,
    )


def _words(part: Any) -> list[str]:
    """All texts of a story, in order."""
    if isinstance(part, Paragraph):
        return [part.getPlainText()]
    if isinstance(part, kit.Badge):
        return [part.word]
    if isinstance(part, kit.Bar):
        return [f"{number} {name}" for name, number, _ in part.parts]
    if isinstance(part, KeepTogether):
        return _words(part._content)
    if isinstance(part, Table):
        return _words(part._cellvalues)
    return [word for item in part for word in _words(item)] if isinstance(part, (list, tuple)) and not isinstance(part, Flowable) else []


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch):
    """Makes the file and gives back its texts."""
    texts: list[str] = []
    build = kit.build
    monkeypatch.setattr(kit, "build", lambda story, **about: (texts.extend(_words(story)), build(story, **about))[1])

    def make(report: ExecutionReportResponse) -> list[str]:
        texts.clear()
        assert run_report_pdf(report).startswith(b"%PDF-")
        return list(texts)

    return make


def test_the_verdict_comes_first_and_each_problem_once(made) -> None:
    bug = ConfirmedBugSummarySchema(
        bug_id=3, test_result_id=3, test_case_id=3, title="x", severity="high", expected_behavior="a", actual_behavior="b", suggested_fix="Check the id before saving.",
        code_places="app/form.py:12", related_target="/form", status="open",
    )
    cases = [_case(1, "passed", "PASSED"), _case(2, explanation="The button did nothing. AI check: the goal of the test was not reached."), _case(3, category="CONFIRMED_BUG")]
    texts = made(_report(cases, [bug], planned=5, passed_tests=1, failed_tests=2, inconclusive_tests=2))
    text = "\n".join(texts)
    assert "1 of 5 tests passed" in texts
    assert "2 tests failed and 2 tests did not run. 1 bug of the website is confirmed." in texts
    assert "2 Not run" in texts and "0 Not clear" not in texts
    assert texts.index("1. Saves the form 3") < texts.index("2. Saves the form 2")  # the proven one first
    assert text.count("1. Saves the form 3") == text.count("Check the id before saving.") == text.count("The button did nothing.") == 1
    assert "In the code: app/form.py:12" in texts and "High severity" in texts
    assert "Opinion of the AI: The goal of the test was not reached." in texts
    assert "1 h 2 min" in texts and "1 January 2027, 09:05 UTC" in texts
    assert "SUSPECTED_FAILURE" not in text and "[FE-" not in text


@pytest.mark.parametrize(("report", "verdict"), [
    (_report([]), "No tests were run"),
    (_report([_case(1, "passed", "PASSED")], passed_tests=1), "The test passed"),
    (_report([_case(n, "passed", "PASSED") for n in (1, 2)], passed_tests=2), "All 2 tests passed"),
    (_report([_case(1, "error", "INFRASTRUCTURE_ERROR")], infrastructure_errors=1), "The test did not pass"),
])
def test_runs_of_every_kind(made, report: ExecutionReportResponse, verdict: str) -> None:
    assert verdict in made(report)


def test_very_long_texts_many_steps_and_many_problems_still_make_a_file(made) -> None:
    long = {"explanation": "word " * 3000, "actual_result": "x" * 5000, "error_message": "y" * 5000, "expected_result": "z " * 4000, "related_target": "/" + "p" * 900}
    texts = made(_report([_case(1, steps=200, **long), _case(2, steps=0), *(_case(n, "blocked", "SOMETHING_NEW") for n in range(3, 60))], failed_tests=59))
    assert "and 160 more steps" in texts


def test_the_screenshot_is_in_the_file_and_a_bad_one_is_no_problem(made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path / "storage"))
    (tmp_path / "storage").mkdir()
    Image.new("RGB", (1920, 3500), "teal").save(tmp_path / "storage" / "a_failure.png")
    (tmp_path / "storage" / "broken.png").write_bytes(b"no picture")
    Image.new("RGB", (10, 10)).save(tmp_path / "outside.png")
    label = "THE PAGE AT THE END OF THE TEST"
    assert label in made(_report([_case(1, shot="a_failure.png")], failed_tests=1))
    for path in ("broken.png", "gone.png", "../outside.png"):
        assert label not in made(_report([_case(1, shot=path)], failed_tests=1))
    assert stored_file("a_failure.png") and stored_file("../outside.png") is None


def test_steps_do_not_tell_what_is_typed() -> None:
    assert describe_step({"action": "fill", "selector": "#user_password", "value": "Secret#1"}) == "Fill in “user password”"
    assert describe_step({"action": "navigate", "url": "https://a.example/login?token=abc"}) == "Open the page /login"
    assert describe_step({"method": "POST", "path": "/api/orders"}) == "Send POST /api/orders"
    assert describe_step({"action": "something_new"}) == "Something new"


def test_other_alphabets_and_codes_in_titles() -> None:
    assert kit.safe("3 pages: نظام إدارة الطوابير | Qwaiting") == "3 pages: (text in another alphabet) | Qwaiting"
    assert kit.safe("स्वागत है <b> → café €5 ✓") == "(text in another alphabet) &lt;b&gt; -&gt; café €5 "
    assert kit.plain_title("[ui_assertion_failure] [FE-001] Saves") == "Saves"
    assert kit.plain_title("[FE-001]") == "[FE-001]"
