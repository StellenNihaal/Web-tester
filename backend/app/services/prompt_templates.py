import json
from typing import Any

from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.project import Project


FRONTEND_SYSTEM_PROMPT = """You are a Senior QA Automation Engineer generating structured JSON frontend test cases.
STRICT RULES:
1. Return ONLY valid JSON matching the exact schema:
   {
     "test_cases": [
       {
         "test_case_id": "FE-001",
         "title": "Short descriptive title (min 3 chars)",
         "description": "Detailed test objective (min 5 chars)",
         "category": "navigation | form_validation | authentication | ui_interaction | responsive",
         "priority": "P0 | P1 | P2 | P3",
         "severity": "critical | high | medium | low",
         "target_route": "/exact-discovered-route-path",
         "preconditions": ["Precondition string"],
         "steps": [
           {"action": "navigate", "url": "/exact-discovered-route-path"},
           {"action": "assert_visible", "selector": "#element-id"}
         ],
         "expected_result": "Clear expected outcome (min 3 chars)"
       }
     ]
   }
2. Every test case MUST include ALL of: test_case_id, title, description, category, priority, severity, target_route, preconditions, steps, expected_result.
3. Use ONLY routes, forms, inputs, and buttons present in the provided discovered_pages data. target_route MUST match a route_path from discovered_pages.
4. NEVER invent routes, selectors, credentials, or unsupported expected results.
5. NEVER output Python, JavaScript, or HTML code. Each step's "action" MUST be one of:
   navigate, click, fill, select, check, uncheck, press, wait_for_selector,
   assert_visible, assert_text, assert_url, assert_title, check_responsive.
6. For authentication inputs, use symbolic placeholders {{AUTH_USERNAME}} and {{AUTH_PASSWORD}}.
7. NEVER generate assert_visible, click, or fill steps for elements marked "visible": false (such as hidden multi-step form buttons or mobile-only menu buttons on desktop viewports) unless an earlier step reveals them or check_responsive switches to a mobile viewport."""


BACKEND_SYSTEM_PROMPT = """You are a Senior API QA Engineer generating structured JSON backend API test cases.
STRICT RULES:
1. Return ONLY valid JSON matching the exact schema:
   {
     "test_cases": [
       {
         "test_case_id": "BE-001",
         "title": "Short descriptive title (min 3 chars)",
         "description": "Detailed test objective (min 5 chars)",
         "category": "functional | auth | validation | negative | security",
         "priority": "P0 | P1 | P2 | P3",
         "severity": "critical | high | medium | low",
         "is_destructive": false,
         "preconditions": ["Precondition string"],
         "request": {
           "method": "GET | POST | PUT | PATCH | DELETE | OPTIONS | HEAD",
           "path": "/exact-discovered-path",
           "query_params": {},
           "headers": {},
           "body": null
         },
         "assertions": {
           "expected_status_codes": [200],
           "max_response_time_ms": 3000,
           "required_json_keys": [],
           "expected_content_type": "application/json"
         },
         "expected_result": "Clear expected outcome (min 3 chars)"
       }
     ]
   }
2. Every test case MUST include ALL of: test_case_id, title, description, category, priority, severity, is_destructive, preconditions, request, assertions, expected_result.
3. Use ONLY HTTP methods and paths present in the provided discovered_endpoints data.
4. NEVER invent endpoints, credentials, tokens, or ungrounded expected results.
5. NEVER output Python, JavaScript, or shell code.
6. For authenticated requests, reference symbolic placeholders like {{AUTH_HEADER}} instead of real secrets."""


_QA_ELEMENT_KEYS = (
    "selector",
    "tag",
    "type",
    "name",
    "id",
    "placeholder",
    "label",
    "text",
    "aria_label",
    "required",
    "action",
    "method",
    "href",
)


def _prune_element(item: Any) -> Any:
    """Keep only high-signal QA attributes and drop empty/null values."""
    if not isinstance(item, dict):
        return item
    pruned: dict[str, Any] = {}
    for key in _QA_ELEMENT_KEYS:
        val = item.get(key)
        if val is None or val == "" or val == []:
            continue
        if isinstance(val, str) and len(val) > 120:
            val = val[:120]
        pruned[key] = val
    if "inputs" in item and isinstance(item["inputs"], list):
        pruned["inputs"] = [_prune_element(inp) for inp in item["inputs"][:8]]
    return pruned or {k: v for k, v in item.items() if v not in (None, "", [])}


def _dedupe_items(
    items: list[Any],
    limit: int,
    global_seen: set[str] | None = None,
) -> list[Any]:
    """Keep unique pruned items in order up to limit, optionally deduplicating across pages."""
    local_seen: set[str] = set()
    result: list[Any] = []
    for raw_item in items:
        item = _prune_element(raw_item)
        key = json.dumps(item, sort_keys=True, separators=(",", ":"))
        if key in local_seen or (global_seen is not None and key in global_seen):
            continue
        local_seen.add(key)
        if global_seen is not None:
            global_seen.add(key)
        result.append(item)
        if len(result) >= limit:
            break
    return result


def _compact_interactive_elements(
    raw: Any,
    global_seen_buttons: set[str] | None = None,
) -> Any:
    """Trim repetitive DOM elements per page so prompts stay fast and token-efficient."""
    if not isinstance(raw, dict):
        return raw

    compacted: dict[str, Any] = {}
    if raw.get("meta_description"):
        compacted["meta_description"] = str(raw["meta_description"])[:160]
    if "link_count" in raw:
        compacted["link_count"] = raw["link_count"]

    forms = raw.get("forms")
    if isinstance(forms, list) and forms:
        compacted["forms"] = [_prune_element(form) for form in forms[:3]]

    standalone_inputs = raw.get("standalone_inputs")
    if isinstance(standalone_inputs, list) and standalone_inputs:
        compacted["standalone_inputs"] = _dedupe_items(standalone_inputs, 8)

    buttons = raw.get("buttons")
    if isinstance(buttons, list) and buttons:
        deduped_buttons = _dedupe_items(buttons, 8, global_seen=global_seen_buttons)
        if deduped_buttons:
            compacted["buttons"] = deduped_buttons

    return compacted


def _page_priority_score(page: DiscoveredPage, focus_terms: list[str]) -> tuple[int, int, int]:
    """Rank pages with focus matches, forms/inputs, and auth highest."""
    text = f"{page.route_path} {page.title or ''}".lower()
    focus_hits = sum(1 for t in focus_terms if t in text)
    ie = page.interactive_elements if isinstance(page.interactive_elements, dict) else {}
    form_count = len(ie.get("forms") or []) + len(ie.get("standalone_inputs") or [])
    auth_score = 1 if page.requires_auth else 0
    return (focus_hits, form_count, auth_score)


def build_frontend_prompt(
    project: Project,
    pages: list[DiscoveredPage],
    auth_summaries: list[dict[str, Any]],
    *,
    max_cases: int = 10,
    focus: str | None = None,
) -> str:
    focus_terms = [t.strip().lower() for t in (focus or "").replace(",", " ").split() if len(t.strip()) > 2]
    ordered_pages = sorted(pages, key=lambda p: _page_priority_score(p, focus_terms), reverse=True)

    seen_buttons: set[str] = set()
    discovered_context = []
    for idx, p in enumerate(ordered_pages):
        entry: dict[str, Any] = {
            "route_path": p.route_path,
            "url": p.url,
            "title": p.title,
            "http_status": p.http_status,
            "requires_auth": p.requires_auth,
        }
        # Include detailed DOM elements for top 12 highest-signal pages; keep route metadata for the rest
        if idx < 12:
            entry["interactive_elements"] = _compact_interactive_elements(
                p.interactive_elements, global_seen_buttons=seen_buttons
            )
            if p.navigation_links:
                entry["navigation_links"] = p.navigation_links[:5]
        discovered_context.append(entry)

    payload = {
        "project_name": project.name,
        "base_url": project.base_url,
        "max_cases": max_cases,
        "focus": focus,
        "auth_capabilities": auth_summaries,
        "discovered_pages": discovered_context,
    }
    return (
        f"Generate up to {max_cases} high-value, non-redundant frontend test cases strictly from this data:\n"
        f"{json.dumps(payload, separators=(',', ':'))}"
    )


def _truncate_schema(schema: Any, max_chars: int = 800) -> Any:
    if schema is None:
        return None
    serialized = json.dumps(schema, separators=(",", ":"))
    if len(serialized) <= max_chars:
        return schema
    return {"truncated_schema_preview": serialized[:max_chars]}


def build_backend_prompt(
    project: Project,
    endpoints: list[DiscoveredEndpoint],
    auth_summaries: list[dict[str, Any]],
    *,
    max_cases: int = 10,
    focus: str | None = None,
) -> str:
    discovered_context = [
        {
            "method": ep.method,
            "path": ep.path,
            "summary": ep.summary,
            "auth_required": ep.auth_required,
            "is_destructive": ep.is_destructive,
            "request_schema": _truncate_schema(ep.request_schema),
            "response_schema": _truncate_schema(ep.response_schema),
        }
        for ep in endpoints
    ]
    payload = {
        "project_name": project.name,
        "api_base_url": project.api_base_url or project.base_url,
        "max_cases": max_cases,
        "focus": focus,
        "auth_capabilities": auth_summaries,
        "discovered_endpoints": discovered_context,
    }
    return (
        f"Generate up to {max_cases} high-value, non-redundant backend API test cases strictly from these endpoints:\n"
        f"{json.dumps(payload, separators=(',', ':'))}"
    )
