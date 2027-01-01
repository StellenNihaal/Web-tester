import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import ValidationError

from app.automation.playwright_script import ScriptError, read_script
from app.automation.browser_scenario import BrowserScenarioError, compile_browser_scenario
from app.automation.required_fields import EXPECTS_REFUSAL_RE
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.schemas.test_generation import (
    BackendGeneratedCase,
    BackendGenerationOutput,
    FrontendGeneratedCase,
    FrontendGenerationOutput,
)
from app.services.selector_grounding import click_openers_first, unreachable_step, use_crawled_selectors, use_listed_choices
from app.services.setting_tests import choose_required_lists, put_back_for_real, saves_data, strengthen, unclear_click
from app.services.website_analyzer import password_form

logger = logging.getLogger(__name__)


class TestValidationError(ValueError):
    """Raised when AI-generated JSON fails schema, safety, or grounding validation."""


_CODE_INJECTION_PATTERNS = [
    re.compile(r"\beval\s*\(", re.IGNORECASE),
    re.compile(r"\bexec\s*\(", re.IGNORECASE),
    re.compile(r"\b__import__\s*\(", re.IGNORECASE),
    re.compile(r"\bsubprocess\.", re.IGNORECASE),
    re.compile(r"\bos\.system\s*\(", re.IGNORECASE),
    re.compile(r"<\s*script\b", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
]


def _scan_for_code_injection(value: Any) -> None:
    if isinstance(value, str):
        for pattern in _CODE_INJECTION_PATTERNS:
            if pattern.search(value):
                raise TestValidationError(
                    f"Rejected test definition containing disallowed code-like pattern: {pattern.pattern}"
                )
    elif isinstance(value, dict):
        for v in value.values():
            _scan_for_code_injection(v)
    elif isinstance(value, list):
        for item in value:
            _scan_for_code_injection(item)


def normalize_route(route_or_url: str) -> str:
    parsed = urlparse(route_or_url.strip())
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return path


def _extract_fenced_block(text: str) -> str:
    """Extract JSON from markdown code fences anywhere in the response."""
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _strip_trailing_commas(text: str) -> str:
    """Remove trailing commas before '}' or ']' without altering string literals."""
    out: list[str] = []
    in_string = False
    escape = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in ("}", "]"):
                i += 1
                continue

        out.append(ch)
        i += 1
    return "".join(out)


def _decode_json_candidate(text: str) -> Any:
    """Decode full JSON or the first complete JSON object/array from text."""
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError as exc:
        obj_idx = text.find("{")
        arr_idx = text.find("[")
        indices = [idx for idx in (obj_idx, arr_idx) if idx != -1]
        if not indices:
            raise exc
        start = min(indices)
        data, _ = json.JSONDecoder(strict=False).raw_decode(text, start)
        return data


def parse_json_output(raw_text: str) -> dict[str, Any]:
    """Parse raw LLM response text into a JSON dictionary, handling common LLM formatting quirks."""
    cleaned = raw_text.lstrip("\ufeff").strip()
    if not cleaned:
        raise TestValidationError("AI output is empty.")

    cleaned = _extract_fenced_block(cleaned)
    try:
        data = _decode_json_candidate(cleaned)
    except json.JSONDecodeError:
        repaired = _strip_trailing_commas(cleaned)
        try:
            data = _decode_json_candidate(repaired)
        except json.JSONDecodeError as exc:
            raise TestValidationError(f"AI output is not valid JSON: {exc}") from exc

    if isinstance(data, list):
        return {"test_cases": data}
    if not isinstance(data, dict):
        raise TestValidationError("AI output root must be a JSON object.")
    return data


def _read_scripts(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Turn the script of each test into its steps. A test whose script cannot be read is left out, not the others."""
    cases = payload.get("test_cases")
    if not isinstance(cases, list):
        return payload, []
    kept: list[Any] = []
    problems: list[str] = []
    for case in cases:
        if isinstance(case, dict) and isinstance(case.get("script"), str) and case["script"].strip():
            try:
                case = {**case, "steps": read_script(case["script"])}
            except ScriptError as exc:
                if not case.get("steps"):
                    problems.append(f"{case.get('test_case_id') or 'a test'}: its script cannot be used. {exc}")
                    continue
                case = {**case, "script": None}
        kept.append(case)
    return {**payload, "test_cases": kept}, problems


def _why_not_runnable(case: FrontendGeneratedCase, base_url: str) -> str | None:
    """The reason the executor would refuse this case as written, or None if it can run."""
    definition = {
        "start_url": case.target_route,
        "steps": [s.model_dump(exclude_none=True) for s in case.steps],
    }
    try:
        # Which credentials exist is only known when the case runs, so every placeholder is accepted here.
        compile_browser_scenario(
            definition,
            base_url=base_url,
            available_secrets=set(re.findall(r"\{\{[A-Z0-9_]+\}\}", json.dumps(definition))),
            authenticated=True,
        )
    except BrowserScenarioError as exc:
        return str(exc)
    return None


def _undiscovered_route(case: FrontendGeneratedCase, allowed_routes: set[str]) -> str | None:
    if normalize_route(case.target_route) not in allowed_routes:
        return f"it references undiscovered route '{case.target_route}'"
    for step in case.steps:
        if step.action == "navigate" and step.url and normalize_route(step.url) not in allowed_routes:
            return f"it navigates to undiscovered route '{step.url}'"
    return None


def _only_opens_auth_page(case: FrontendGeneratedCase, auth_routes: set[str]) -> bool:
    """Whether the case looks at a login or sign-up page without ever submitting its form."""
    return normalize_route(case.target_route) in auth_routes and not any(
        s.action in ("click", "double_click", "press") for s in case.steps
    )


def _proves_nothing(case: FrontendGeneratedCase) -> bool:
    """Whether its only check is the address of the page it already was on, for an action that should work.

    Such a test cannot fail when the website does nothing. That the page stays open proves only a refusal.
    """
    opened, acted, checks = None, False, []
    for step in case.steps:
        if step.action == "navigate":
            opened, acted = normalize_route(step.url or ""), False
        elif step.action in ("click", "double_click", "press"):
            acted = True
        elif step.action.startswith("assert_"):
            checks.append(acted and step.action == "assert_url" and normalize_route(step.url or "") == opened)
    return bool(checks) and all(checks) and not EXPECTS_REFUSAL_RE.search(case.title)


def validate_frontend_generation(
    raw_output: str | dict[str, Any],
    discovered_pages: list[DiscoveredPage],
    *,
    environment: str = "production",
) -> list[FrontendGeneratedCase]:
    """Validate AI-generated frontend tests against Pydantic schema, safety rules, and discovered routes.

    Outside production, a test that changes a setting is completed so that it saves, checks and puts it back.
    """
    if not discovered_pages:
        raise TestValidationError("Cannot validate frontend tests without discovered pages.")

    payload = parse_json_output(raw_output) if isinstance(raw_output, str) else raw_output
    payload, unreadable = _read_scripts(payload)
    if unreadable and not payload["test_cases"]:
        raise TestValidationError(f"No generated frontend test is usable. {'; '.join(unreadable)}")
    try:
        parsed = FrontendGenerationOutput.model_validate(payload)
    except ValidationError as exc:
        raise TestValidationError(f"Frontend test schema validation failed: {exc}") from exc

    allowed_routes = {normalize_route(p.route_path) for p in discovered_pages} | {
        normalize_route(p.url) for p in discovered_pages
    }

    for case in parsed.test_cases:
        _scan_for_code_injection(case.model_dump())

    auth_routes = {normalize_route(p.route_path) for p in discovered_pages if password_form(p) is not None}

    pages_by_route = {normalize_route(p.route_path): p for p in discovered_pages}
    may_change_data = environment != "production"

    # One incomplete case must not cost the whole batch, but it must not reach approval either.
    runnable: list[FrontendGeneratedCase] = []
    problems: list[str] = unreadable
    for case in parsed.test_cases:
        problem = _undiscovered_route(case, allowed_routes) or _why_not_runnable(case, discovered_pages[0].url)
        if problem is None:
            case = use_crawled_selectors(case, pages_by_route, normalize_route)
            case = click_openers_first(case, pages_by_route, normalize_route)
            case = use_listed_choices(case, pages_by_route, normalize_route)
        if problem is None and _only_opens_auth_page(case, auth_routes):
            problem = "it opens a login or sign-up page without submitting the form"
        problem = problem or unclear_click(case, pages_by_route, normalize_route)
        problem = problem or unreachable_step(case, pages_by_route, normalize_route)
        if problem is None:
            case = choose_required_lists(case, pages_by_route, normalize_route)
            case = put_back_for_real(case)
            case = strengthen(case, pages_by_route, normalize_route, may_change_data=may_change_data)
            if not may_change_data and (case.is_destructive or saves_data(case.title, case.steps)):
                problem = "it changes data, which is not allowed on a production website"
        if problem is None:
            runnable.append(case)
        else:
            problems.append(f"{case.test_case_id}: {problem}")
    # Better one weak test than none, so they are left out only when others remain.
    telling = [c for c in runnable if not _proves_nothing(c)]
    if telling:
        problems += [f"{c.test_case_id}: its only check is true before it does anything" for c in runnable if c not in telling]
        runnable = telling
    if problems:
        logger.warning("Discarded %d unusable generated test(s): %s", len(problems), "; ".join(problems))
    if not runnable:
        raise TestValidationError(f"No generated frontend test is usable. {'; '.join(problems)}")
    return runnable


def validate_backend_generation(
    raw_output: str | dict[str, Any],
    discovered_endpoints: list[DiscoveredEndpoint],
) -> list[BackendGeneratedCase]:
    """Validate AI-generated backend tests against Pydantic schema, safety rules, and discovered endpoints."""
    if not discovered_endpoints:
        raise TestValidationError("Cannot validate backend tests without discovered endpoints.")

    payload = parse_json_output(raw_output) if isinstance(raw_output, str) else raw_output
    try:
        parsed = BackendGenerationOutput.model_validate(payload)
    except ValidationError as exc:
        raise TestValidationError(f"Backend test schema validation failed: {exc}") from exc

    allowed_endpoints = {
        (ep.method.upper(), ep.path.strip()) for ep in discovered_endpoints
    }

    for case in parsed.test_cases:
        _scan_for_code_injection(case.model_dump())
        key = (case.request.method.upper(), case.request.path.strip())
        if key not in allowed_endpoints:
            raise TestValidationError(
                f"Test '{case.test_case_id}' references undiscovered endpoint '{key[0]} {key[1]}'."
            )

    return parsed.test_cases
