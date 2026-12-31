"""The longer answers of the conversation, after an exploration, a plan and a run.

They are put together from saved data by fixed rules, so they are there at once, and every sentence in them is true.
"""
import re
from typing import Any

from sqlalchemy.orm import Session

from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.services.exploration_notes import exploration_notes, newest_pages, path_of, plain, problems_of
from app.services.failure_explanation import explain_failure
from app.services.failure_triage import by_rules, stopped_at_login
from app.services.project_overview import latest_results, login_state

_WEIGHT = {"critical": 0, "high": 1, "medium": 2, "low": 3}
_CLICKS = {"click", "double_click", "press"}


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def title_of(case: TestCase | None, fallback: str = "A deleted test") -> str:
    """"[FE-001] Order tea" -> "Order tea"."""
    text = plain(case.title if case else fallback, 160)
    return text.split("]", 1)[1].strip() if text.startswith("[") and "]" in text else text


def use_case(case: TestCase) -> str:
    words = case.category.replace("_", " ").replace("-", " ").strip()
    return f"{'API: ' if case.module_type == 'backend' else ''}{words[:1].upper()}{words[1:]}"


def _part(title: str, lines: list[str]) -> str:
    return f"**{title}**\n" + "\n".join(lines) if lines else ""


def _join(*parts: str) -> str:
    return "\n\n".join(p for p in parts if p)


def _definition(case: TestCase) -> dict[str, Any]:
    return case.structured_definition if isinstance(case.structured_definition, dict) else {}


def pages_of_test(case: TestCase) -> list[str]:
    definition = _definition(case)
    urls = [definition.get("start_url"), *(s.get("url") for s in definition.get("steps") or [] if isinstance(s, dict))]
    return list(dict.fromkeys(path_of(u) for u in urls if u))


# --- After an exploration ------------------------------------------------------------------------

def explored(db: Session, project: Project) -> str:
    notes = exploration_notes(db, project)
    if notes is None:
        return ""
    wanted = [s for s in notes.sections if s.title in ("Sign-in", "Page by page", "Possible problems")]
    parts = [_part(s.title, [f"- {i}" for i in s.items[:6]]) for s in wanted]
    return _join(*parts, "The full notes are in the Exploration tab." if parts else "")


# --- After tests were written --------------------------------------------------------------------

def _covered(cases: list[TestCase]) -> list[str]:
    groups: dict[str, list[TestCase]] = {}
    for case in sorted(cases, key=lambda c: _WEIGHT.get(c.severity, 2)):
        groups.setdefault(use_case(case), []).append(case)
    lines = []
    for name, group in list(groups.items())[:8]:
        lines.append(f"- **{name}** ({group[0].severity}):")
        for case in group[:5]:
            expects = plain(case.expected_result, 170).rstrip(".")
            lines.append(f"  - {title_of(case)}{f': {expects}' if len(expects) > 3 else ''}")
        if len(group) > 5:
            lines.append(f"  - and {len(group) - 5} more")
    if len(groups) > 8:
        lines.append(f"- and {len(groups) - 8} more use cases")
    return lines


def _may_trip(db: Session, project: Project, cases: list[TestCase]) -> list[str]:
    lines = []
    inside = [c for c in cases if _definition(c).get("session") == "authenticated"]
    login = login_state(db, project.id) if inside else None
    if inside and login is None:
        lines.append(f"- {plural(len(inside), 'test')} need{'s' if len(inside) == 1 else ''} a login, and none is saved. Open the live browser and log in once before the run.")
    elif inside and login is not None and login.state == "failed":
        lines.append(f"- {plural(len(inside), 'test')} need{'s' if len(inside) == 1 else ''} the saved login, and it did not work the last time.")
    changing = [c for c in cases if c.is_destructive]
    if changing:
        names = ", ".join(f"“{title_of(c)}”" for c in changing[:3])
        lines.append(f"- {plural(len(changing), 'test')} change{'s' if len(changing) == 1 else ''} data on the website ({names}{' and others' if len(changing) > 3 else ''}). They stay unticked until you choose them.")
    guesses = [plain(a, 200) for c in cases for a in (_definition(c).get("rag_metadata") or {}).get("assumptions") or [] if isinstance(a, str)]
    lines += [f"- I assumed: {g}" for g in list(dict.fromkeys(guesses))[:4]]
    return lines


def _left(db: Session, project: Project) -> list[str]:
    """Pages that no test opens."""
    cases = db.query(TestCase).filter(TestCase.project_id == project.id, TestCase.module_type == "frontend", TestCase.approval_status != "rejected")
    touched = {path for case in cases for path in pages_of_test(case)}
    left = [path_of(p.route_path) for p in newest_pages(db, project.id) if p.category not in ("error", "legal") and path_of(p.route_path) not in touched]
    if not left or not touched:
        return []
    return [f"- {', '.join(f'`{p}`' for p in left[:8])}{f' and {len(left) - 8} more' if len(left) > 8 else ''}"]


def planned(db: Session, project: Project, cases: list[TestCase]) -> str:
    if not cases:
        return ""
    return _join(
        _part("What's covered", _covered(cases)),
        _part("Where a run might trip", _may_trip(db, project, cases)),
        _part("Possible problems I saw while exploring", [f"- {p}" for p in problems_of(newest_pages(db, project.id))[:4]]),
        _part("Left for later, no test opens these pages", _left(db, project)),
    )


# --- After a run ---------------------------------------------------------------------------------

def _took(runs: list[TestRun]) -> str:
    seconds = sum(max(0, int((r.finished_at - r.started_at).total_seconds())) for r in runs if r.started_at and r.finished_at)
    return f" in {seconds // 60}m {seconds % 60}s" if seconds >= 60 else f" in {seconds}s" if seconds else ""


def failure_text(result: TestResult, case: TestCase | None, limit: int) -> str:
    text = explain_failure(result, case) or ""
    if "technical details below" in text:  # there are none in a conversation
        text = str(result.error_description or "")
    return plain(re.sub(r"^Step \d+ of \d+: ", "", text or str(result.error_description or "")), limit)


def _stopped_at(result: TestResult) -> str:
    snapshot = result.response_snapshot if isinstance(result.response_snapshot, dict) else {}
    states = [s.get("status") for s in snapshot.get("step_results") or [] if isinstance(s, dict)]
    first = next((n for n, s in enumerate(states, start=1) if s in ("failed", "error")), None)
    return f" (step {first} of {len(states)})" if first else ""


def ran(db: Session, project: Project, runs: list[TestRun]) -> str:
    """What the run showed. Not said here: who is at fault, because that takes a closer look."""
    results = db.query(TestResult).filter(TestResult.test_run_id.in_([r.id for r in runs] or [0])).order_by(TestResult.id).all()
    if not results:
        return ""
    cases = {c.id: c for c in db.query(TestCase).filter(TestCase.id.in_({r.test_case_id for r in results}))}
    good = [r for r in results if r.status == "passed"]
    wrong = [r for r in results if r.status in ("failed", "error")]
    where = f"{'Run' if len(runs) == 1 else 'Runs'} {', '.join(f'`#{r.id}`' for r in runs)} on `{project.base_url}` ({project.environment_type}){_took(runs)}."
    locked_out = [r for r in wrong if stopped_at_login(r)]
    if wrong and len(locked_out) == len(results):
        return _join(
            f"{where} It did not test the app: {'the only case was' if len(results) == 1 else f'all {len(results)} cases were'} blocked at the login.",
            _part("Why", [f"- {failure_text(locked_out[0], cases.get(locked_out[0].test_case_id), 400)}"]),
            _part("What to do", ["- Log in once in the live browser (Setup tab, or the banner in Test Cases). Saved logins expire after a while.", "- Then write /run, and the same tests start again."]),
        )
    by_cause: dict[str, list[TestResult]] = {}
    for result in wrong:
        by_cause.setdefault(by_rules(result, cases.get(result.test_case_id))[1], []).append(result)
    lines = []
    for cause, group in sorted(by_cause.items(), key=lambda c: -len(c[1]))[:6]:
        lines.append(f"- **{cause}** ({plural(len(group), 'test')}):")
        for result in group[:4]:
            case = cases.get(result.test_case_id)
            said = failure_text(result, case, 400)
            lines.append(f"  - {title_of(case)}{_stopped_at(result)}{f': {said}' if said else ''}")
        if len(group) > 4:
            lines.append(f"  - and {len(group) - 4} more")
    changes = {r.result_id: r.change for r in latest_results(db, project.id) if r.change}
    changed = [
        f"- {title_of(cases.get(r.test_case_id))} {'passed before and does not now' if changes[r.id] == 'broke' else 'passes again'}"
        for r in results if r.id in changes
    ]
    works = [f"- {title_of(cases.get(r.test_case_id))}" for r in good]
    return _join(
        where,
        _part("What did not work", lines),
        _part("What changed since the runs before", changed[:8]),
        _part("What works", [*works[:8], *([f"- and {len(works) - 8} more"] if len(works) > 8 else [])]),
    )


def judged(items: list[dict[str, Any]]) -> str:
    """What to do about the failures, after each one was looked at. The card below has the details."""
    def names(verdict: str) -> list[dict[str, Any]]:
        return [i for i in items if i["verdict"] == verdict]

    def told(item: dict[str, Any]) -> str:
        fix = plain(item.get("fix"), 220)
        return f"- {title_of(None, item['title'])}: {plain(item['cause'], 160)}.{f' {fix}' if fix else ''}"

    return _join(
        _part("To fix in the website", [told(i) for i in names("app")[:6]]),
        _part("Tests to write again", [told(i) for i in names("test")[:6]]),
        _part("In the way of the tests", [told(i) for i in names("blocked")[:4]]),
        _part("What I would do now", [
            *(["- Give the fix prompt below to your developer or coding assistant."] if names("app") or names("unclear") else []),
            *(["- Let me write the wrong tests again. I never change what a test expects only to make it pass."] if names("test") else []),
            "- Run the failed tests again after that, with /rerun.",
        ]),
    )


# --- The steps of finished work ------------------------------------------------------------------

def steps_of(db: Session, job: Any) -> list[dict[str, str]]:
    """What a finished job did, one line each, as the conversation shows it: {"text", "state": "ok" or "wrong"}."""
    result = job.result_reference or {}
    if job.job_type == "website_crawl":
        found = [{"text": f"Opened {path_of(p.route_path)}", "state": "wrong" if p.category == "error" else "ok"} for p in newest_pages(db, job.project_id)] if job.status == "completed" else []
    elif job.job_type.endswith("_test_generation"):
        cases = db.query(TestCase).filter(TestCase.id.in_(result.get("test_case_ids") or [0])).order_by(TestCase.id)
        found = [{"text": f"Wrote “{title_of(c)}”", "state": "ok"} for c in cases]
    elif job.job_type.endswith("_execution"):
        rows = db.query(TestResult.status, TestCase.title).join(TestCase, TestCase.id == TestResult.test_case_id).filter(TestResult.test_run_id == int(result.get("run_id") or 0)).order_by(TestResult.id)
        found = [{"text": title_of(None, title), "state": "ok" if status == "passed" else "wrong"} for status, title in rows]
    else:
        found = []
    more = len(found) - 40
    return [*found[:40], *([{"text": f"and {more} more", "state": "ok"}] if more > 0 else [])]
