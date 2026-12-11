import json
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import ValidationError

from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.schemas.test_generation import (
    BackendGeneratedCase,
    BackendGenerationOutput,
    FrontendGeneratedCase,
    FrontendGenerationOutput,
)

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


def _normalize_route(route_or_url: str) -> str:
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


def validate_frontend_generation(
    raw_output: str | dict[str, Any],
    discovered_pages: list[DiscoveredPage],
) -> list[FrontendGeneratedCase]:
    """Validate AI-generated frontend tests against Pydantic schema, safety rules, and discovered routes."""
    if not discovered_pages:
        raise TestValidationError("Cannot validate frontend tests without discovered pages.")

    payload = parse_json_output(raw_output) if isinstance(raw_output, str) else raw_output
    try:
        parsed = FrontendGenerationOutput.model_validate(payload)
    except ValidationError as exc:
        raise TestValidationError(f"Frontend test schema validation failed: {exc}") from exc

    allowed_routes = {_normalize_route(p.route_path) for p in discovered_pages} | {
        _normalize_route(p.url) for p in discovered_pages
    }

    for case in parsed.test_cases:
        _scan_for_code_injection(case.model_dump())
        norm_target = _normalize_route(case.target_route)
        if norm_target not in allowed_routes:
            raise TestValidationError(
                f"Test '{case.test_case_id}' references undiscovered route '{case.target_route}'."
            )
        for step in case.steps:
            if step.action == "navigate" and step.url:
                if _normalize_route(step.url) not in allowed_routes:
                    raise TestValidationError(
                        f"Test '{case.test_case_id}' navigates to undiscovered route '{step.url}'."
                    )

    return parsed.test_cases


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
