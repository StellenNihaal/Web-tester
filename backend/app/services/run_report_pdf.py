"""The report of a test run as a PDF to send around: the verdict first, then each problem once, then all tests."""
import re
from typing import Any

from reportlab.platypus import PageBreak, Paragraph, Spacer, Table

from app.schemas.reporting import ConfirmedBugSummarySchema, ExecutionReportResponse, ExecutionTestCaseResultSchema
from app.services import pdf_kit as kit
from app.services.failure_explanation import describe_step

_RESULT = {
    "passed": ("Passed", kit.GREEN), "passed_with_warnings": ("Passed, warning", kit.OLIVE), "failed": ("Failed", kit.RED), "blocked": ("Blocked", kit.AMBER),
    "error": ("Tool problem", kit.VIOLET), "skipped": ("Skipped", kit.GREY), "inconclusive": ("Not clear", kit.BLUE),
}
# In this order, the most important first.
_PROBLEM = {
    "CONFIRMED_BUG": ("Confirmed bug", kit.RED), "SUSPECTED_FAILURE": ("Possible bug", kit.AMBER), "BLOCKED": ("Blocked", kit.AMBER),
    "INCONCLUSIVE": ("Not clear", kit.BLUE), "TEST_DEFINITION_ERROR": ("The test needs a change", kit.BLUE), "INFRASTRUCTURE_ERROR": ("Tool problem", kit.VIOLET),
}
_MEANING = {
    "Confirmed bug": "There is proof that the website is at fault, such as a server error.",
    "Possible bug": "A check failed, but the website or the test may be wrong. Look at it before you report it.",
    "Blocked": "The test could not get to what it should check.",
    "Not clear": "The test ran, but its result proves neither that the feature works nor that it is broken.",
    "The test needs a change": "The test itself is written wrongly.",
    "Tool problem": "The browser or the connection failed, not the website.",
}
MAX_PICTURES = 40
_MAX_STEPS = 40
_STATUS = {"completed": "Completed", "partially_completed": "Ended early", "cancelled": "Stopped", "failed": "Did not finish", "running": "Still running", "queued": "Waiting to start"}


def _problem(case: ExecutionTestCaseResultSchema) -> tuple[str, Any]:
    return _PROBLEM.get(case.failure_category, _PROBLEM["INCONCLUSIVE"])


def _not_run(report: ExecutionReportResponse) -> int:
    """The statistics count these as not clear."""
    return max(0, report.statistics.total_test_cases - report.statistics.executed_test_cases)


def _verdict(report: ExecutionReportResponse) -> tuple[str, str]:
    s = report.statistics
    passed, total = s.passed_tests + s.passed_with_warnings_tests, s.total_test_cases
    if not total:
        return "No tests were run", "This run holds no results."
    said = []
    if s.failed_tests:
        said.append(f"{kit.count(s.failed_tests, 'test')} failed")
    if s.blocked_tests:
        said.append(f"{kit.count(s.blocked_tests, 'test')} could not get to the end")
    missing = _not_run(report)
    if unclear := s.inconclusive_tests - missing:
        said.append(f"{kit.count(unclear, 'test')} gave no clear result")
    if s.infrastructure_errors:
        said.append(f"{kit.count(s.infrastructure_errors, 'test')} stopped because of the browser or the connection")
    if s.skipped_tests:
        said.append(f"{kit.count(s.skipped_tests, 'test was', 'tests were')} skipped")
    if missing:
        said.append(f"{kit.count(missing, 'test')} did not run")
    text = (", ".join(said[:-1]) + " and " + said[-1] if len(said) > 1 else said[0]) + "." if said else "Every check of this run was successful."
    if s.passed_with_warnings_tests:
        text += f" {s.passed_with_warnings_tests} of the passed tests {'has' if s.passed_with_warnings_tests == 1 else 'have'} a warning."
    if s.confirmed_bugs:
        text += f" {kit.count(s.confirmed_bugs, 'bug')} of the website {'is' if s.confirmed_bugs == 1 else 'are'} confirmed."
    elif said:
        text += " No bug of the website is confirmed yet."
    if total == 1:
        return "The test passed" if passed else "The test did not pass", text
    return f"All {total} tests passed" if passed == total else f"{passed} of {total} tests passed", text


def _first_page(report: ExecutionReportResponse, problems: list[ExecutionTestCaseResultSchema]) -> list[Any]:
    run, s = report.summary, report.statistics
    title, text = _verdict(report)
    inner = kit.WIDTH - 24
    bar = kit.Bar([
        ("Passed", s.passed_tests, kit.GREEN), ("Passed with a warning", s.passed_with_warnings_tests, kit.OLIVE), ("Failed", s.failed_tests, kit.RED),
        ("Blocked", s.blocked_tests, kit.AMBER), ("Tool problem", s.infrastructure_errors, kit.VIOLET), ("Skipped", s.skipped_tests, kit.GREY),
        ("Not clear", s.inconclusive_tests - _not_run(report), kit.BLUE), ("Not run", _not_run(report), kit.STONE),
    ], inner)
    story = [
        *kit.title_block("Test report", run.project_name, run.website_url),
        kit.card([Paragraph(title, kit.LEAD), Paragraph(text, kit.BODY), Spacer(1, 9), bar]),
        Spacer(1, 8),
        kit.figures([
            ("Tests", s.total_test_cases, kit.INK),
            ("Passed", s.passed_tests + s.passed_with_warnings_tests, kit.GREEN),
            ("Failed", s.failed_tests, kit.RED if s.failed_tests else kit.INK),
            ("Confirmed bugs", s.confirmed_bugs, kit.RED if s.confirmed_bugs else kit.INK),
            ("Duration", kit.how_long(run.total_duration_ms), kit.INK),
        ]),
        Spacer(1, 10),
        kit.facts([
            ("Started", kit.when(run.start_time)), ("Run", f"#{run.execution_id}"),
            ("Ended", kit.when(run.end_time)), ("Status", _STATUS.get(run.overall_status, run.overall_status.capitalize())),
            ("Environment", run.environment.capitalize()), ("Tested", "API" if run.execution_type == "backend" else "Website"),
        ]),
    ]
    if problems:
        story += kit.heading("What needs attention")
        rows = [
            [Paragraph(str(n), kit.SMALL), kit.Badge(*_problem(case)), Paragraph(kit.safe(kit.plain_title(case.test_title), 140), kit.STRONG), Paragraph(kit.safe(case.related_target, 90), kit.SMALL)]
            for n, case in enumerate(problems, start=1)
        ]
        story.append(kit.listing(["", "RESULT", "TEST", "WHERE"], rows, [5, 24, 45, 26]))
    return story


def _reason(case: ExecutionTestCaseResultSchema) -> list[Any]:
    """Why, in plain words. The opinion of the AI stands on its own, so nobody takes it for a fact."""
    told = case.explanation or case.actual_result or case.error_message or "No reason was recorded."
    reason, _, opinion = told.partition(" AI check: ")
    lines = [Paragraph(kit.safe(reason, 1500), kit.BODY)]
    if opinion:
        lines += [Spacer(1, 3), Paragraph(f"<b>Opinion of the AI:</b> {kit.safe(opinion[:1].upper() + opinion[1:], 700)}", kit.BODY)]
    return lines


def _steps(case: ExecutionTestCaseResultSchema, width: float) -> Table | None:
    if not case.test_steps:
        return None
    rows = []
    for n, step in enumerate(case.test_steps[:_MAX_STEPS]):
        outcome = case.step_outcomes[n] if n < len(case.step_outcomes) else ""
        words = kit.safe(describe_step(step), 220) + (" <i>(not run)</i>" if outcome == "not_run" else "")
        rows.append([kit.Sign(outcome == "passed") if outcome in ("passed", "failed", "error") else "", Paragraph(f"{n + 1}.", kit.BODY), Paragraph(words, kit.BODY)])
    if len(case.test_steps) > _MAX_STEPS:
        rows.append(["", "", Paragraph(f"and {len(case.test_steps) - _MAX_STEPS} more steps", kit.SMALL)])
    return Table(rows, colWidths=[13, 17, width - 30], style=[
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
    ])


def _problem_details(number: int, case: ExecutionTestCaseResultSchema, bug: ConfirmedBugSummarySchema | None, with_picture: bool) -> list[Any]:
    badges = [kit.Badge(*_problem(case))]
    if bug:
        badges.append(kit.Badge(f"{bug.severity.capitalize()} severity", kit.RED if bug.severity.lower() in ("critical", "high") else kit.AMBER))
    about = [case.test_code or f"Test {case.test_case_id}", case.related_target, f"Priority {case.priority}" if case.priority else "", kit.how_long(case.execution_duration_ms)]
    head = [*kit.item_head(badges, f"{number}. {kit.plain_title(case.test_title)}", about), *_reason(case), Spacer(1, 7)]
    actual = case.actual_result or case.error_message
    rest: list[Any] = [kit.compared(case.expected_result, actual)]
    if bug:
        rest += kit.fix_box(bug.suggested_fix, bug.code_places)

    shots = case.evidence.screenshots if with_picture else []
    chosen = next((s for s in shots if "failure" in s.file_path), shots[-1] if shots else None)
    half = kit.WIDTH * 0.47
    picture = kit.screenshot(chosen.file_path, half) if chosen else None
    beside = picture is not None and len(case.test_steps) <= 9  # a row of a table cannot go on on the next page
    steps = _steps(case, kit.WIDTH - half - 14 if beside else kit.WIDTH)
    label = Paragraph("STEPS OF THE TEST", kit.LABEL)
    shown = [Paragraph("THE PAGE AT THE END OF THE TEST", kit.LABEL), Spacer(1, 2), picture] if picture else []
    if beside:
        rest += [Spacer(1, 8), Table([[[label, steps] if steps else "", shown]], colWidths=[kit.WIDTH - half, half], style=[
            ("VALIGN", (0, 0), (-1, -1), "TOP"), *((side, (0, 0), (-1, -1), 0) for side in ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING")),
        ])]
    else:
        if steps:
            rest += [Spacer(1, 8), label, steps]
        if shown:
            rest += [Spacer(1, 6), kit.together(shown)]
    told = f"{case.explanation} {actual}".lower()
    if any(part.lower() not in told for part in re.split(r"(?<=\.)\s+", case.error_message or "") if part):
        rest += [Spacer(1, 6), Paragraph("MESSAGE FOR DEVELOPERS", kit.LABEL), Paragraph(kit.safe(case.error_message, 900), kit.CODE)]
    return [kit.together([*head, *rest])] if beside else [kit.together([*head, rest[0]]), *rest[1:]]


def _all_tests(report: ExecutionReportResponse) -> list[Any]:
    rows = [
        [
            Paragraph(kit.safe(case.test_code or case.test_case_id), kit.SMALL), Paragraph(kit.safe(kit.plain_title(case.test_title), 160), kit.BODY), Paragraph(kit.safe(case.related_target, 90), kit.SMALL),
            kit.Badge(*_RESULT.get(case.execution_status, _RESULT["inconclusive"])), Paragraph(kit.how_long(case.execution_duration_ms), kit.SMALL),
        ]
        for case in report.test_case_results
    ]
    return [*kit.heading("All tests"), kit.listing(["CODE", "TEST", "WHERE", "RESULT", "TIME"], rows, [11, 42, 22, 18, 9])] if rows else []


def _about(report: ExecutionReportResponse, problems: list[ExecutionTestCaseResultSchema]) -> list[Any]:
    timing, cases = report.summary.timing, report.test_case_results
    kept = [
        kit.count(sum(len(getattr(c.evidence, kind)) for c in cases), one)
        for kind, one in (("screenshots", "screenshot"), ("videos", "video"), ("traces", "browser recording"))
        if any(getattr(c.evidence, kind) for c in cases)
    ]
    story = [
        *kit.heading("About this run"),
        kit.facts([
            ("Waiting time", kit.how_long(timing.queue_wait_ms)), ("Whole run", kit.how_long(timing.overall_execution_duration_ms)),
            ("Tests alone", kit.how_long(timing.sum_test_durations_ms)), ("Preparation", kit.how_long(timing.browser_and_overhead_ms)),
            ("Console", kit.count(sum(len(c.evidence.console_logs) for c in cases), "error")), ("Network", kit.count(sum(len(c.evidence.network_errors) for c in cases), "failed request")),
        ]),
    ]
    if kept:
        story += [Spacer(1, 4), Paragraph(f"{kit.BRAND} keeps {' and '.join([', '.join(kept[:-1]), kept[-1]] if kept[1:] else kept)} of this run. Open the run there to see them.", kit.BODY)]
    if used := [name for name, _ in _PROBLEM.values() if any(_problem(p)[0] == name for p in problems)]:
        story += [Spacer(1, 8), Paragraph("WHAT THE RESULTS MEAN", kit.LABEL), *(Paragraph(f"<b>{name}:</b> {_MEANING[name]}", kit.BODY) for name in used)]
    return story


def run_report_pdf(report: ExecutionReportResponse) -> bytes:
    order = list(_PROBLEM)
    problems = sorted(report.bugs_and_failures.failed_test_cases, key=lambda c: order.index(c.failure_category) if c.failure_category in order else len(order))
    bugs = {bug.test_result_id: bug for bug in report.bugs_and_failures.confirmed_bugs}
    story = _first_page(report, problems)
    if problems:
        story += [PageBreak(), *kit.heading("The problems in detail")]
        for number, case in enumerate(problems, start=1):
            story += _problem_details(number, case, bugs.get(case.test_result_id), number <= MAX_PICTURES)
    story += _all_tests(report) + _about(report, problems)
    run = report.summary
    return kit.build(story, title=f"Test report · Run #{run.execution_id}", footer=f"{run.project_name}  ·  created {kit.when(report.generated_at)}")
