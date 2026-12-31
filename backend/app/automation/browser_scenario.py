"""The contract between saved browser scenarios and FrontendExecutor.

The canonical step is `FrontendActionStep` (API_DESIGN.md 3.2): `navigate` takes `url`, `fill` takes
`value`, assertions take `expected_text` / `expected_pattern`. Functional scenarios describe the same
step with `target`, `input_data`, `secret_refs` and `assertions`; `canonical_step` translates those.

Anything that cannot be translated exactly raises BrowserScenarioError. Nothing is guessed or dropped,
because a step that runs as something else can turn into a false pass.
"""

import re
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from pydantic import ValidationError

from app.automation.playwright_script import ScriptError, read_script
from app.schemas.test_generation import FrontendActionStep


class BrowserScenarioError(ValueError):
    """The saved scenario cannot be executed, or verified, as written."""


_LOCATOR_FIELDS = ("selector", "role", "label", "placeholder", "test_id", "text", "xpath", "alternative_selectors")
_STEP_FIELDS = frozenset(FrontendActionStep.model_fields)
# Read by the executor but not part of the generated-step schema.
_EXECUTOR_FIELDS = frozenset({"wait_until", "ready_selector", "ready_check", "allow_self_heal"})
_CANONICAL_FIELDS = (_STEP_FIELDS | _EXECUTOR_FIELDS) - {"action"}
_FUNCTIONAL_FIELDS = frozenset(
    {
        "step_number", "scope", "description", "expected_outcome", "endpoint_method",
        "target", "input_data", "secret_refs", "assertions",
    }
)

_VALUE_ACTIONS = frozenset({"fill", "type", "select", "select_option"})
_URL_ASSERTIONS = frozenset({"assert_url", "wait_for_url", "assert_http_response"})
_TEXT_ASSERTIONS = frozenset({"assert_text", "assert_title", "wait_for_text"})
_LOCATOR_ACTIONS = frozenset(
    {
        "click", "double_click", "fill", "type", "clear", "select", "select_option", "check", "uncheck",
        "hover", "focus", "press", "wait_for_selector", "wait_for_element", "upload_file", "download_file",
        "handle_popup", "assert_visible", "assert_hidden", "assert_text", "assert_enabled", "assert_disabled",
        "assert_checked", "assert_attribute", "assert_element_count", "toggle", "assert_value", "restore_value",
    }
)
# Steps that fail when the expected behaviour is absent. A pass needs at least one of them.
_VERIFYING_ACTIONS = frozenset(
    {"wait_for_selector", "wait_for_element", "check_responsive", "download_file", "handle_popup"}
) | _URL_ASSERTIONS | _TEXT_ASSERTIONS | {a for a in _LOCATOR_ACTIONS if a.startswith("assert_")}

# Produced only from a functional scenario's expected results; never accepted from a saved step.
ASSERT_ROUTE = "assert_route"
ASSERT_PAGE_STATUS = "assert_page_status"

_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")
_REDACTED_RE = re.compile(r"\[REDACTED\]|%5BREDACTED%5D", re.IGNORECASE)


@dataclass(frozen=True)
class BrowserStep:
    source: str  # where the step was declared, e.g. "step 2 assertion 1"
    params: dict[str, Any]

    @property
    def action(self) -> str:
        return self.params["action"]

    @property
    def target(self) -> str | None:
        for key in ("url", "expected_pattern", "frame_selector", *_LOCATOR_FIELDS):
            if self.params.get(key):
                return str(self.params[key])
        return None


@dataclass(frozen=True)
class BrowserScenario:
    steps: list[BrowserStep]
    start_url: str | None  # opened first when the steps do not begin with `navigate`
    expected_statuses: list[int] = field(default_factory=list)
    preconditions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def verifies(self) -> bool:
        """Whether a pass would mean that an expectation was actually checked."""
        return any(s.action in _VERIFYING_ACTIONS or s.action in (ASSERT_ROUTE, ASSERT_PAGE_STATUS) for s in self.steps)

    @property
    def expects_homepage(self) -> bool:
        """Whether the scenario itself expects to end up on the site root."""
        return any(
            s.action in _URL_ASSERTIONS | {ASSERT_ROUTE}
            and (s.params.get("expected_pattern") or s.params.get("url")) == "/"
            for s in self.steps
        )


def resolve_route(base_url: str, route: str) -> str:
    """Absolute URL for a saved route; absolute URLs are kept (the target policy still checks them)."""
    return urljoin(base_url.rstrip("/") + "/", route.lstrip("/"))


def is_site_root(base_url: str, url: str) -> bool:
    parts = urlsplit(url)
    root = urlsplit(base_url).path.rstrip("/")
    return parts.path.rstrip("/") == root and not parts.query and not parts.fragment


def route_matches(base_url: str, expected: str, actual_url: str) -> bool:
    """Compare a page URL with an expected route: exact path for `/route`, wildcard for `*`, else substring."""
    if "*" in expected:
        pattern = ".*".join(re.escape(part) for part in re.split(r"\*+", expected))
        return re.search(pattern + r"$", actual_url) is not None
    if not expected.startswith(("/", "http://", "https://")):
        return expected in actual_url
    actual = urlsplit(actual_url)
    candidates = {urlsplit(resolve_route(base_url, expected))}
    if expected.startswith("/"):  # the route may already include the base URL's own path
        candidates.add(urlsplit(expected))
    return any(
        actual.path.rstrip("/") == want.path.rstrip("/")
        and (not want.netloc or want.netloc == actual.netloc)
        and (not want.query or want.query == actual.query)
        and (not want.fragment or want.fragment == actual.fragment)
        for want in candidates
    )


def _set(params: dict[str, Any], key: str, value: Any, where: str) -> None:
    if key in params and params[key] != value:
        raise BrowserScenarioError(f"{where} has conflicting values for '{key}': '{params[key]}' and '{value}'.")
    params[key] = value


def _check_route(route: Any, where: str) -> str:
    text = str(route or "").strip()
    if not text:
        raise BrowserScenarioError(f"{where} has no route to open.")
    scheme = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", text)
    if (
        any(c.isspace() for c in text)
        or text.startswith((".", "["))
        or (text.startswith("#") and not text.startswith("#/"))
        or (scheme and scheme.group(1).lower() not in ("http", "https"))
    ):
        raise BrowserScenarioError(f"{where} does not name a route: '{text}'.")
    return text


def _apply_input_data(params: dict[str, Any], data: dict[str, Any], where: str, *, has_target: bool) -> None:
    data = {k: v for k, v in data.items() if v is not None and v != []}
    if params["action"] in _VALUE_ACTIONS and len(data) == 1:
        ((key, value),) = data.items()
        # {"password": "{{AUTH_PASSWORD}}"} on one field can only be that field's value. With a target, so can
        # {"name": "Ada"}, although `name` is otherwise a locator.
        if key not in _CANONICAL_FIELDS or (has_target and key in {*_LOCATOR_FIELDS, "name"}):
            if not _REDACTED_RE.search(str(value)):
                _set(params, "value", value, where)
            return
    extra: list[str] = []
    for key, value in data.items():
        if key in _CANONICAL_FIELDS:
            _set(params, key, value, where)
        elif key == "key" and params["action"] == "press":
            _set(params, "value", value, where)
        else:
            extra.append(key)
    if extra:
        raise BrowserScenarioError(
            f"{where} has input fields that '{params['action']}' cannot use: {sorted(extra)} (given: {sorted(data)})."
        )


def _apply_target(params: dict[str, Any], target: str, where: str, warnings: list[str]) -> None:
    action = params["action"]
    if action == "navigate":
        _set(params, "url", target, where)
    elif action in _URL_ASSERTIONS:
        if not params.get("expected_pattern") and not params.get("url"):
            params["expected_pattern"] = target
    elif action == "switch_frame":
        _set(params, "frame_selector", target, where)
    elif action in _LOCATOR_ACTIONS or action == "scroll":
        if not any(params.get(k) for k in _LOCATOR_FIELDS if k != "selector"):
            _set(params, "selector", target, where)
    else:
        warnings.append(f"{where}: '{action}' does not use target '{target}'.")


def canonical_step(raw: dict[str, Any], where: str, warnings: list[str] | None = None) -> dict[str, Any]:
    """Translate one saved step, in either format, to the fields its executor handler reads."""
    warnings = warnings if warnings is not None else []
    if not isinstance(raw, dict):
        raise BrowserScenarioError(f"{where} is not a step definition.")
    action = str(raw.get("action") or "").strip().lower()
    if not action:
        raise BrowserScenarioError(f"{where} has no action (fields: {sorted(raw)}).")
    unknown = sorted(raw.keys() - _CANONICAL_FIELDS - _FUNCTIONAL_FIELDS - {"action"})
    if unknown:
        raise BrowserScenarioError(f"{where} has unsupported fields: {unknown}.")

    params: dict[str, Any] = {"action": action}
    params.update({k: raw[k] for k in _CANONICAL_FIELDS if raw.get(k) is not None and raw[k] != []})
    target = str(raw.get("target") or "").strip()
    # Rows saved before `url` was written repeat the target as `selector`, even for routes.
    if target and params.get("selector") == target and action not in _LOCATOR_ACTIONS | {"scroll"}:
        del params["selector"]

    _apply_input_data(params, raw.get("input_data") or {}, where, has_target=bool(target or params.get("selector")))
    refs = [r.get("secret_ref") if isinstance(r, dict) else r for r in raw.get("secret_refs") or []]
    if action in _VALUE_ACTIONS and "value" not in params and len(refs) == 1:
        params["value"] = refs[0]
    if target:
        _apply_target(params, target, where, warnings)
    for key in ("value", "expected_text"):
        if isinstance(params.get(key), (int, float)) and not isinstance(params[key], bool):
            params[key] = str(params[key])

    try:
        FrontendActionStep.model_validate({k: v for k, v in params.items() if k in _STEP_FIELDS})
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        if "action" in fields:
            raise BrowserScenarioError(f"Unsupported action '{action}' in {where}.") from None
        raise BrowserScenarioError(f"{where} ('{action}') has invalid values for: {fields}.") from None
    return params


def _check_runnable(step: BrowserStep, *, functional: bool) -> None:
    """Reject a step whose handler would otherwise fall back to a default or compare with nothing."""
    p, action, where = step.params, step.action, f"{step.source} ('{step.action}')"
    if any(_REDACTED_RE.search(str(v)) for v in p.values()):
        raise BrowserScenarioError(f"{where} needs a value that was redacted when the scenario was saved.")
    if action == "navigate":
        p["url"] = _check_route(p.get("url"), where)
    if action in _LOCATOR_ACTIONS and not any(p.get(k) for k in _LOCATOR_FIELDS):
        raise BrowserScenarioError(f"{where} is missing a valid selector or locator.")
    selector = str(p.get("selector") or "")
    if selector.startswith("/") and not selector.startswith("//"):
        raise BrowserScenarioError(f"{where} has a route where a selector is needed: '{selector}'.")
    if functional and action in _VALUE_ACTIONS and p.get("value") is None:
        raise BrowserScenarioError(f"{where} has no input value.")
    if action in _TEXT_ASSERTIONS and not (p.get("expected_text") or p.get("value")):
        raise BrowserScenarioError(f"{where} has no expected text to compare with.")
    if action in _URL_ASSERTIONS and not (p.get("expected_pattern") or p.get("url")):
        raise BrowserScenarioError(f"{where} has no expected URL to compare with.")
    if action == "assert_attribute" and (
        not p.get("attribute") or (p.get("value") is None and p.get("expected_text") is None)
    ):
        raise BrowserScenarioError(f"{where} needs both an attribute and its expected value.")


def _assertion_step(raw: Any, where: str, warnings: list[str]) -> BrowserStep:
    """Assertions use the step format. `type` may replace `action`, and the `assert_` prefix is optional."""
    data = dict(raw) if isinstance(raw, dict) else {}
    name = str(data.pop("action", None) or data.pop("type", None) or "").strip().lower()
    if not name:
        raise BrowserScenarioError(f"{where} has no executable assertion (found: {sorted(data) or raw!r}).")
    action = f"assert_{name}" if f"assert_{name}" in _VERIFYING_ACTIONS else name
    if action not in _VERIFYING_ACTIONS:
        raise BrowserScenarioError(f"Unsupported assertion '{name}' in {where}.")
    if action in _URL_ASSERTIONS and "value" in data:
        data.setdefault("expected_pattern", data.pop("value"))
    return BrowserStep(where, canonical_step({"action": action, **data}, where, warnings))


def _with_unique_values(value: Any, unique: str) -> Any:
    """`{{UNIQUE}}` becomes the same new number everywhere in one run, so a test that adds a record can run again."""
    if isinstance(value, str):
        return value.replace("{{UNIQUE}}", unique)
    if isinstance(value, list):
        return [_with_unique_values(item, unique) for item in value]
    if isinstance(value, dict):
        return {key: _with_unique_values(item, unique) for key, item in value.items()}
    return value


def compile_browser_scenario(
    definition: dict[str, Any],
    *,
    base_url: str,
    available_secrets: Collection[str] = (),
    authenticated: bool = False,
) -> BrowserScenario:
    """Turn TestCase.structured_definition into the exact steps and assertions to execute.

    A test with a `script` runs what the script says. It is read line by line, never executed as code.
    Otherwise `steps` is authoritative, because that is what people edit. Expected results, and
    assertions missing from rows saved in the older format, come from the stored functional scenario.
    """
    if definition.get("script"):
        try:
            definition = {**definition, "steps": read_script(str(definition["script"]))}
        except ScriptError as exc:
            raise BrowserScenarioError(f"The script of this test cannot be used. {exc}") from exc
    definition = _with_unique_values(definition, f"{time.time_ns() // 1_000_000 % 10**9:09d}")
    stored = definition.get("functional_scenario")
    functional = isinstance(stored, dict)
    stored = stored if functional else {}
    stored_steps = {s.get("step_number"): s for s in stored.get("steps") or []}

    raw_steps = definition.get("steps") or stored.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise BrowserScenarioError("The scenario has no steps to execute.")

    warnings: list[str] = []
    steps: list[BrowserStep] = []
    for index, raw in enumerate(raw_steps, start=1):
        where = f"step {index}"
        if not isinstance(raw, dict):
            raise BrowserScenarioError(f"{where} is not a step definition.")
        original = stored_steps.get(raw.get("step_number")) or {}
        merged = {**{k: original[k] for k in ("secret_refs", "assertions") if original.get(k)}, **raw}
        params = canonical_step(merged, where, warnings)
        if params["action"] == "navigate" and not params.get("url") and not functional:
            # Generated cases declare their page once, as target_route/start_url.
            params["url"] = definition.get("start_url") or definition.get("target_route")
        steps.append(BrowserStep(where, params))
        for n, assertion in enumerate(merged.get("assertions") or [], start=1):
            steps.append(_assertion_step(assertion, f"{where} assertion {n}", warnings))

    statuses: list[int] = []
    for index, expected in enumerate(stored.get("expected_results") or [], start=1):
        where = f"expected result {index}"
        if expected.get("expected_status_codes"):
            codes = [int(c) for c in expected["expected_status_codes"]]
            statuses.extend(codes)
            steps.append(BrowserStep(where, {"action": ASSERT_PAGE_STATUS, "expected_statuses": codes}))
        if expected.get("expected_url_pattern"):
            steps.append(
                BrowserStep(where, {"action": ASSERT_ROUTE, "expected_pattern": expected["expected_url_pattern"]})
            )
        for n, assertion in enumerate(expected.get("assertions") or [], start=1):
            steps.append(_assertion_step(assertion, f"{where} assertion {n}", warnings))

    for step in steps:
        _check_runnable(step, functional=functional)
        # Never swap in a similar-looking element for an assertion, or for a functional scenario's own selector.
        if functional or step.action in _VERIFYING_ACTIONS:
            step.params["allow_self_heal"] = False

    start_url: str | None = None
    if steps[0].action != "navigate":
        declared = definition.get("start_url") or definition.get("target_route")
        # For a functional scenario, start_url is only the plan's target; the site root says nothing about the page.
        if not declared or (functional and is_site_root(base_url, resolve_route(base_url, str(declared)))):
            raise BrowserScenarioError("The scenario has no route: it neither navigates nor declares a start page.")
        start_url = _check_route(declared, "start_url")

    changed: set[str] = set()
    for step in steps:
        selector = str(step.params.get("selector") or "")
        if step.action in ("assert_value", "restore_value") and (not selector or selector not in changed):
            raise BrowserScenarioError(f"{step.source} ('{step.action}') names a field that no earlier step changes.")
        if step.action in ("fill", "type", "clear", "select", "select_option", "check", "uncheck", "toggle"):
            changed.add(selector)

    needed = {p for s in steps for v in s.params.values() for p in _PLACEHOLDER_RE.findall(str(v))}
    missing = sorted(needed - set(available_secrets))
    if missing:
        raise BrowserScenarioError(f"The scenario needs an authentication profile that provides {', '.join(missing)}.")
    if any(str(s.params.get("value") or "").startswith("vault:") for s in steps):
        raise BrowserScenarioError("The scenario uses a vault: secret reference, which browser steps cannot resolve.")
    needs_auth = [
        d.get("target_id") for d in stored.get("dependencies") or [] if d.get("dependency_type") == "auth_profile"
    ]
    if needs_auth and not authenticated:
        raise BrowserScenarioError(f"The scenario depends on authentication profile {needs_auth}, but none was used.")

    return BrowserScenario(
        steps=steps,
        start_url=start_url,
        expected_statuses=statuses,
        preconditions=[str(p) for p in definition.get("preconditions") or []],
        warnings=warnings,
    )
