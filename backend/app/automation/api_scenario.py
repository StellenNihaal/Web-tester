"""The contract between saved API scenarios and ApiExecutor.

The canonical form is `request` + `assertions` (`BackendRequestSpec` and `BackendAssertion`, API_DESIGN.md
3.3). Functional scenarios describe the same call as an `api_request` step: `target` is the path,
`endpoint_method` the method, `input_data` the other request fields, and `assertions` the checks. A
scenario with several calls keeps them as ordered steps.

Anything that cannot be translated or sent exactly raises ApiScenarioError. Nothing is guessed, defaulted
or dropped, because a request that is sent as something else can turn into a false pass.
"""

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlsplit

import jsonschema
from pydantic import ValidationError

from app.schemas.test_generation import BackendAssertion, BackendRequestSpec
from app.security.redaction import SENSITIVE_KEY_PATTERN


class ApiScenarioError(ValueError):
    """The saved scenario cannot be sent, or verified, as written."""


API_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"})
_REQUEST_FIELDS = frozenset(BackendRequestSpec.model_fields)
_STEP_INPUT_FIELDS = _REQUEST_FIELDS - {"method", "path"}
_ASSERTION_FIELDS = frozenset(BackendAssertion.model_fields)
_LIST_ASSERTIONS = frozenset({"required_json_keys", "body_contains"})
# A response time alone says nothing about what the API answered.
_VERIFYING_ASSERTIONS = _ASSERTION_FIELDS - {"max_response_time_ms"}

_REF_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
_VARIABLE_RE = re.compile(r"\{\{\s*[A-Za-z_][\w.-]*\s*\}\}")
_REDACTED_RE = re.compile(r"\[REDACTED\]|%5BREDACTED%5D|\*\*\*REDACTED\*\*\*", re.IGNORECASE)
_PATH_PARAM_RE = re.compile(r"(?<!\{)\{([^{}/]+)\}(?!\})|(?<=/):([A-Za-z_]\w*)(?=/|$)")
_FORM = "application/x-www-form-urlencoded"


@dataclass(frozen=True)
class ApiCall:
    source: str  # where the request was declared, e.g. "request" or "step 2"
    request: dict[str, Any]
    assertions: dict[str, Any]

    @property
    def verifies(self) -> bool:
        return any(self.assertions.get(k) for k in _VERIFYING_ASSERTIONS)


@dataclass(frozen=True)
class ApiScenario:
    calls: list[ApiCall]
    depends_on: list[tuple[str, str]] = field(default_factory=list)  # (scenario ID, required outcome)
    preconditions: list[str] = field(default_factory=list)

    @property
    def verifies(self) -> bool:
        """Whether a pass would mean that an expectation was actually checked."""
        return any(c.verifies for c in self.calls)


@dataclass(frozen=True)
class PreparedRequest:
    """A request with every reference resolved. Holds secrets: never store or log it."""

    method: str
    url: str
    headers: dict[str, str]
    data: bytes | None


# --- Translation -----------------------------------------------------------------------------


def _present(data: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None and v != [] and v != {}}


def _merge_assertions(target: dict[str, Any], extra: Any, where: str) -> None:
    """Add checks to a call. Two different expectations for the same thing are an error, not a choice."""
    if not isinstance(extra, dict):
        raise ApiScenarioError(f"{where} is not an API assertion: {extra!r}.")
    unknown = sorted(extra.keys() - _ASSERTION_FIELDS)
    if unknown:
        raise ApiScenarioError(f"{where} has unsupported assertion fields: {unknown}.")
    for key, value in _present(extra).items():
        if key in _LIST_ASSERTIONS and isinstance(value, list):
            target[key] = list(dict.fromkeys([*target.get(key, []), *map(str, value)]))
        elif key == "expected_status_codes" and isinstance(target.get(key), list) and isinstance(value, list):
            if set(target[key]) != set(value):
                raise ApiScenarioError(f"{where} expects HTTP {value}, but the scenario also expects {target[key]}.")
        elif key in target and target[key] != value:
            raise ApiScenarioError(f"{where} has a conflicting value for '{key}'.")
        else:
            target[key] = value


def _request_from_step(step: dict[str, Any], where: str) -> dict[str, Any]:
    action = str(step.get("action") or "").strip().lower()
    if action != "api_request":
        raise ApiScenarioError(f"Unsupported action '{action}' in {where}; API scenarios support 'api_request'.")
    if step.get("scope") == "frontend":
        raise ApiScenarioError(f"{where} is a browser step, which an API scenario cannot run.")
    data = step.get("input_data") or {}
    unknown = sorted(data.keys() - _STEP_INPUT_FIELDS)
    if unknown:
        raise ApiScenarioError(
            f"{where} has input fields {unknown}, without saying where they belong in the request "
            f"(use {sorted(_STEP_INPUT_FIELDS)})."
        )
    # `body` keeps an explicit empty value; other empty fields mean "not given".
    request = {k: v for k, v in data.items() if v is not None and (k == "body" or v not in ("", [], {}))}
    request.update(_present({"method": step.get("endpoint_method"), "path": step.get("target")}))
    return request


def functional_calls(steps: Any, expected_results: Any) -> list[ApiCall]:
    """Translate functional steps and expected results. Expected results describe the last response."""
    if not isinstance(steps, list) or not steps:
        raise ApiScenarioError("The scenario has no API request to send.")
    calls: list[ApiCall] = []
    for index, step in enumerate(steps, start=1):
        where = f"step {index}"
        if not isinstance(step, dict):
            raise ApiScenarioError(f"{where} is not a step definition.")
        assertions: dict[str, Any] = {}
        for n, assertion in enumerate(step.get("assertions") or [], start=1):
            _merge_assertions(assertions, assertion, f"{where} assertion {n}")
        calls.append(ApiCall(where, _request_from_step(step, where), assertions))
    for index, expected in enumerate(expected_results or [], start=1):
        where = f"expected result {index}"
        if expected.get("expected_url_pattern"):
            raise ApiScenarioError(f"{where} expects a page URL, which an API scenario cannot check.")
        last = calls[-1].assertions
        _merge_assertions(last, {"expected_status_codes": expected.get("expected_status_codes")}, where)
        for n, assertion in enumerate(expected.get("assertions") or [], start=1):
            _merge_assertions(last, assertion, f"{where} assertion {n}")
    return calls


# --- Validation ------------------------------------------------------------------------------


def _strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (str(k), *_strings(v))]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def _invalid_fields(exc: ValidationError, *, ignore: str | None = None) -> list[str]:
    return sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"] and (e["loc"][0], e["type"]) != (ignore, "missing")})


def _check_assertions(assertions: dict[str, Any], where: str) -> None:
    unknown = sorted(assertions.keys() - _ASSERTION_FIELDS)
    if unknown:
        raise ApiScenarioError(f"{where} has unsupported assertion fields: {unknown}.")
    try:
        BackendAssertion.model_validate(assertions)
    except ValidationError as exc:
        # Status codes are required for approval, but a scenario may be verified by its body alone.
        invalid = _invalid_fields(exc, ignore="expected_status_codes")
        if invalid:
            raise ApiScenarioError(f"{where} has invalid values for: {invalid}.") from None
    schema = assertions.get("json_schema")
    if schema:
        try:
            jsonschema.validators.validator_for(schema).check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise ApiScenarioError(f"{where} has an invalid JSON schema: {exc.message}") from None
        refs = [r for r in _schema_refs(schema) if not r.startswith("#")]
        if refs:
            # Resolving these would fetch a URL that the target policy never approved.
            raise ApiScenarioError(f"{where} has a JSON schema with an external $ref: {refs}.")


def _schema_refs(node: Any) -> list[str]:
    if isinstance(node, list):
        return [r for v in node for r in _schema_refs(v)]
    if not isinstance(node, dict):
        return []
    own = [v for k, v in node.items() if k in ("$ref", "$dynamicRef", "$recursiveRef") and isinstance(v, str)]
    return own + [r for v in node.values() for r in _schema_refs(v)]


def _check_call(call: ApiCall) -> ApiCall:
    request, where = {k: v for k, v in call.request.items() if v is not None}, call.source
    unknown = sorted(request.keys() - _REQUEST_FIELDS)
    if unknown:
        raise ApiScenarioError(f"{where} has unsupported request fields: {unknown}.")
    method = str(request.get("method") or "").strip().upper()
    if not method:
        raise ApiScenarioError(f"{where} has no HTTP method.")
    if method not in API_METHODS:
        raise ApiScenarioError(f"Unsupported HTTP method '{method}' in {where}.")
    request["method"] = method
    if not str(request.get("path") or "").partition("?")[0].strip():
        raise ApiScenarioError(f"{where} has no endpoint to request.")
    try:
        BackendRequestSpec.model_validate(request)
    except ValidationError as exc:
        raise ApiScenarioError(f"{where} has invalid values for: {_invalid_fields(exc)}.") from None
    _check_assertions(call.assertions, where)

    for text in (*_strings(request), *_strings(call.assertions)):
        if _REDACTED_RE.search(text):
            raise ApiScenarioError(f"{where} needs a value that was redacted when the scenario was saved.")
        variable = next((m for m in _VARIABLE_RE.findall(text) if not _REF_RE.fullmatch(m)), None)
        if variable:
            raise ApiScenarioError(f"{where} uses the unknown variable {variable}.")
    return ApiCall(where, request, call.assertions)


def compile_api_scenario(
    definition: dict[str, Any],
    *,
    available_secrets: Collection[str] | None = None,
    authenticated: bool = True,
) -> ApiScenario:
    """Turn TestCase.structured_definition into the exact requests and assertions to execute.

    `request`/`assertions` are authoritative, because that is what reviewers edit and approve. Scenarios
    with several calls, and rows saved before `request` was written, are read from their steps.
    With available_secrets=None (at review time), references are not required to resolve yet.
    """
    stored = definition.get("functional_scenario")
    stored = stored if isinstance(stored, dict) else {}
    steps = definition.get("steps") or stored.get("steps")
    request = definition.get("request")
    if request:
        if not isinstance(request, dict):
            raise ApiScenarioError("The scenario's request is not a request definition.")
        assertions = definition.get("assertions")
        if not assertions and steps:
            assertions = functional_calls(steps, stored.get("expected_results"))[-1].assertions
        if assertions and not isinstance(assertions, dict):
            raise ApiScenarioError("The scenario's assertions are not an assertion definition.")
        calls = [ApiCall("request", request, _present(assertions or {}))]
    else:
        calls = functional_calls(steps, stored.get("expected_results"))
    calls = [_check_call(c) for c in calls]

    refs = {r for c in calls for s in _strings(c.request) for r in _REF_RE.findall(s)}
    declared = [
        str(r.get("secret_ref") if isinstance(r, dict) else r)
        for s in steps or [] if isinstance(s, dict)
        for r in s.get("secret_refs") or []
    ]
    refs.update(r for s in declared for r in _REF_RE.findall(s))
    if any(s.startswith("vault:") for s in (*declared, *(s for c in calls for s in _strings(c.request)))):
        raise ApiScenarioError("The scenario uses a vault: secret reference, which API requests cannot resolve.")
    if available_secrets is not None:
        missing = sorted("{{%s}}" % r for r in refs - set(available_secrets))
        if missing:
            raise ApiScenarioError(
                f"The scenario needs an authentication profile that provides {', '.join(missing)}."
            )
    dependencies = [d for d in stored.get("dependencies") or [] if isinstance(d, dict)]
    needs_auth = [d.get("target_id") for d in dependencies if d.get("dependency_type") == "auth_profile"]
    if needs_auth and not authenticated:
        raise ApiScenarioError(f"The scenario depends on authentication profile {needs_auth}, but none was used.")

    # Building each request proves that its parameters, body and content type fit together.
    for c in calls:
        prepare_request(c, ["http://api.invalid"], {r: "x" for r in refs}, check_origin=False)

    return ApiScenario(
        calls=calls,
        depends_on=[
            (str(d.get("target_id")), str(d.get("required_outcome") or "PASSED"))
            for d in dependencies
            if d.get("dependency_type") == "test_case"
        ],
        preconditions=[str(p) for p in definition.get("preconditions") or []],
    )


# --- Building the request --------------------------------------------------------------------


def _resolve(value: Any, secrets: Mapping[str, str]) -> Any:
    if isinstance(value, dict):
        return {_resolve(k, secrets): _resolve(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, secrets) for v in value]
    return _REF_RE.sub(lambda m: secrets[m.group(1)], value) if isinstance(value, str) else value


def _pairs(data: Mapping[str, Any], what: str) -> list[tuple[str, str]]:
    """Flatten query or form fields; lists repeat the field, booleans use their JSON spelling."""
    pairs: list[tuple[str, str]] = []
    for key, value in data.items():
        for single in value if isinstance(value, list) else [value]:
            if single is None or isinstance(single, (dict, list)):
                raise ApiScenarioError(f"{what} '{key}' has a value that cannot be sent: {single!r}.")
            pairs.append((str(key), str(single).lower() if isinstance(single, bool) else str(single)))
    return pairs


def _fill_path(path: str, params: Mapping[str, Any], where: str) -> str:
    names = {a or b for a, b in _PATH_PARAM_RE.findall(path)}
    missing, unused = sorted(names - params.keys()), sorted(params.keys() - names)
    if missing:
        raise ApiScenarioError(f"{where} has no value for path parameter(s) {missing} in '{path}'.")
    if unused:
        raise ApiScenarioError(f"{where} has path parameter(s) {unused} that '{path}' does not use.")
    values = dict(_pairs(params, "Path parameter"))
    if any(isinstance(v, list) for v in params.values()) or not all(v.strip() for v in values.values()):
        raise ApiScenarioError(f"{where} has an empty or repeated path parameter value.")
    return _PATH_PARAM_RE.sub(lambda m: quote(values[m.group(1) or m.group(2)], safe=""), path)


def _origin(url: str) -> tuple[str, str | None, int | None, str | None]:
    parts = urlsplit(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme.lower())
    return parts.scheme.lower(), parts.hostname, port, parts.username


def resolve_endpoint(base_urls: Sequence[str], path: str, where: str, *, check_origin: bool = True) -> str:
    """Absolute URL for a saved path below the first base URL; full URLs must be on one of the project's own."""
    text = path.strip()
    if any(c.isspace() for c in text) or "\\" in text or "#" in text:
        raise ApiScenarioError(f"{where} does not name an endpoint: '{text}'.")
    if text.startswith("//"):
        raise ApiScenarioError(f"{where} has an endpoint that starts with '//': '{text}'.")
    absolute = re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", text) is not None
    for segment in (urlsplit(text).path if absolute else text.partition("?")[0]).split("/"):
        if unquote(segment) in (".", ".."):
            raise ApiScenarioError(f"{where} has a relative '{unquote(segment)}' in its endpoint: '{text}'.")
    if not absolute:
        return f"{base_urls[0].rstrip('/')}/{text.lstrip('/')}"
    try:
        if check_origin and _origin(text) not in [_origin(b) for b in base_urls]:
            raise ApiScenarioError(f"{where} requests '{text}', which is not on the project's base URL.")
    except ValueError as exc:
        if isinstance(exc, ApiScenarioError):
            raise
        raise ApiScenarioError(f"{where} does not name an endpoint: '{text}'.") from None
    return text


def _encode_body(body: Any, content_type: str | None, where: str) -> tuple[bytes | None, str | None]:
    if body is None:
        return None, content_type
    if isinstance(body, str):  # text is sent exactly as written, including deliberately broken JSON
        return body.encode(), content_type
    kind = (content_type or "application/json").split(";")[0].strip().lower()
    if kind == "application/json" or kind.endswith("+json"):
        return json.dumps(body, ensure_ascii=False).encode(), content_type or kind
    if kind == _FORM and isinstance(body, dict):
        return urlencode(_pairs(body, "Form field")).encode(), content_type
    raise ApiScenarioError(f"{where} has a structured body that cannot be sent as '{content_type}'.")


def prepare_request(
    call: ApiCall,
    base_urls: Sequence[str],
    secrets: Mapping[str, str],
    *,
    auth_params: Mapping[str, str] | None = None,
    check_origin: bool = True,
) -> PreparedRequest:
    """Build the request to send. Pass placeholder text as `secrets` to build a safe copy for evidence."""
    spec, where = call.request, call.source
    path, mark, inline_query = str(spec["path"]).strip().partition("?")
    path = _fill_path(path, _resolve(spec.get("path_params") or {}, secrets), where)
    quoted = {k: quote(v, safe="") for k, v in secrets.items()}
    path, inline_query = _resolve(path, quoted), _resolve(inline_query, quoted)
    url = resolve_endpoint(base_urls, f"{path}{mark}{inline_query}", where, check_origin=check_origin)

    # The scenario's own parameters replace the profile's, as they always have.
    query = {**(auth_params or {}), **_resolve(spec.get("query_params") or {}, secrets)}
    if query:
        url += ("&" if "?" in url else "?") + urlencode(_pairs(query, "Query parameter"))

    headers = _resolve(spec.get("headers") or {}, secrets)
    content_type = next((v for k, v in headers.items() if k.lower() == "content-type"), None)
    declared = spec.get("content_type")
    if declared and content_type and declared.lower() != content_type.lower():
        raise ApiScenarioError(f"{where} declares two content types: '{declared}' and '{content_type}'.")
    data, effective = _encode_body(_resolve(spec.get("body"), secrets), content_type or declared, where)
    if effective and content_type is None:
        headers["Content-Type"] = effective
    return PreparedRequest(method=spec["method"], url=url, headers=headers, data=data)


# --- Checking the response -------------------------------------------------------------------


def _json_difference(expected: Any, actual: Any, path: str = "$") -> str | None:
    """First place where `actual` lacks something in `expected`. Extra object fields are allowed."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key, value in expected.items():
            if key not in actual:
                return f"{path}.{key} is missing"
            found = _json_difference(value, actual[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return f"{path} has {len(actual)} item(s) instead of {len(expected)}"
        pairs = zip(expected, actual, strict=True)
        return next((d for i, (e, a) in enumerate(pairs) if (d := _json_difference(e, a, f"{path}[{i}]"))), None)
    if isinstance(expected, bool) != isinstance(actual, bool) or expected != actual:
        return f"{path} differs from the expected value"
    return None


def _schema_error(instance: Any, schema: dict[str, Any]) -> str | None:
    error = next(iter(jsonschema.validators.validator_for(schema)(schema).iter_errors(instance)), None)
    if error is None:
        return None
    scalar = not isinstance(error.instance, (dict, list)) and not SENSITIVE_KEY_PATTERN.search(error.json_path)
    # Other messages would quote the response, which may hold secrets.
    detail = error.message if scalar or error.validator == "required" else f"'{error.validator}' is not satisfied"
    return f"{error.json_path}: {detail}"


def check_response(
    assertions: Mapping[str, Any],
    *,
    status: int,
    headers: Mapping[str, str],
    body: str,
    elapsed_ms: int,
) -> list[dict[str, Any]]:
    """Evaluate every assertion and report each one; `message` is set only for failures."""
    results: list[dict[str, Any]] = []

    def record(check: str, expected: Any, message: str | None) -> None:
        results.append({"check": check, "expected": expected, "status": "failed" if message else "passed",
                        **({"message": message} if message else {})})

    lowered = {k.lower(): v for k, v in headers.items()}
    try:
        parsed, is_json = json.loads(body), True
    except ValueError:
        parsed, is_json = None, False

    if codes := assertions.get("expected_status_codes"):
        record("expected_status_codes", codes,
               None if status in codes else f"Expected HTTP status in {codes}, got {status}.")
    if (limit := assertions.get("max_response_time_ms")) is not None:
        record("max_response_time_ms", limit,
               None if elapsed_ms <= int(limit) else f"Response time {elapsed_ms}ms exceeded limit {limit}ms.")
    if wanted := assertions.get("expected_content_type"):
        actual = lowered.get("content-type", "")
        record("expected_content_type", wanted,
               None if wanted.lower() in actual.lower() else f"Expected Content-Type '{wanted}', got '{actual}'.")
    for name, value in (assertions.get("expected_headers") or {}).items():
        actual = lowered.get(name.lower())
        matches = actual is not None and re.fullmatch(
            ".*".join(re.escape(p) for p in value.split("*")), actual, re.IGNORECASE | re.DOTALL
        )
        shown = "[REDACTED]" if actual and SENSITIVE_KEY_PATTERN.search(name) else actual
        record(f"expected_headers.{name}", value,
               None if matches else f"Expected header '{name}' to be '{value}', got {shown!r}.")
    if keys := assertions.get("required_json_keys"):
        missing = [k for k in keys if k not in parsed] if isinstance(parsed, dict) else None
        record("required_json_keys", keys, (
            "Expected JSON object response to validate required keys." if missing is None
            else f"Missing expected JSON keys: {missing}" if missing else None
        ))
    if schema := assertions.get("json_schema"):
        found = _schema_error(parsed, schema) if is_json else "the response is not valid JSON"
        record("json_schema", schema, f"Response JSON schema validation failed: {found}" if found else None)
    if (expected := assertions.get("expected_json")) is not None:
        found = _json_difference(expected, parsed) if is_json else "the response is not valid JSON"
        record("expected_json", expected, f"Response body does not match: {found}" if found else None)
    for text in assertions.get("body_contains") or []:
        record("body_contains", text, None if text in body else f"Response body does not contain '{text}'.")
    return results
