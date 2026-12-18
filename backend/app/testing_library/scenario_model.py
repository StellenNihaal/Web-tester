import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.automation.api_scenario import ApiScenarioError, functional_calls
from app.automation.browser_scenario import BrowserScenarioError, canonical_step
from app.schemas.test_generation import BackendGeneratedCase, FrontendGeneratedCase
from app.security.redaction import SECRET_REFERENCE_PATTERN, redact_request_definition, redact_sensitive_data

FUNCTIONAL_SCENARIO_SCHEMA_VERSION = "2.0"

_SECRET_PLACEHOLDER_RE = re.compile(r"^(\{\{[A-Z0-9_]+\}\}|vault:[A-Za-z0-9_.:-]+|\[REDACTED\])$")
_RAW_CREDENTIAL_KEY_RE = re.compile(
    r"(password|passwd|secret|api_key|apikey|access_key|token|authorization|cookie|credential)",
    re.IGNORECASE,
)
_RAW_TOKEN_VALUE_RE = re.compile(
    r"(-----BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+)?PRIVATE\s+KEY-----|\bAKIA[0-9A-Z]{16}\b|\bBearer\s+[A-Za-z0-9\-._~+/]{12,}=*)",
    re.IGNORECASE,
)


def _validate_no_raw_secrets(mapping: dict[str, Any], *, context: str) -> dict[str, Any]:
    """Reject raw credential/token literals inside test definitions; require secret_refs or placeholders."""
    def _walk(node: Any, key_hint: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                _walk(v, str(k))
            return
        if isinstance(node, list):
            for item in node:
                _walk(item, key_hint)
            return
        if isinstance(node, str):
            val = node.strip()
            if not val or _SECRET_PLACEHOLDER_RE.match(val) or SECRET_REFERENCE_PATTERN.fullmatch(val):
                return
            if _RAW_TOKEN_VALUE_RE.search(val):
                raise ValueError(
                    f"Raw secret or bearer token detected in {context}; use SecretReference placeholders instead."
                )
            if key_hint and _RAW_CREDENTIAL_KEY_RE.search(key_hint):
                raise ValueError(
                    f"Raw credential value for '{key_hint}' is not allowed in {context}; use '{{{{SECRET_NAME}}}}' or SecretReference."
                )

    _walk(mapping)
    return mapping


class SecretReference(BaseModel):
    """Reference to a securely managed secret without embedding raw secret material."""

    secret_ref: str = Field(
        ...,
        pattern=r"^(\{\{[A-Z0-9_]+\}\}|vault:[a-zA-Z0-9_.-]+)$",
    )
    purpose: str = Field(..., min_length=2, max_length=120)


class TestPrecondition(BaseModel):
    """Explicit prerequisite state, role, configuration, or data condition."""

    precondition_id: Optional[str] = Field(default=None, max_length=64)
    description: str = Field(..., min_length=2, max_length=500)
    precondition_type: Literal[
        "auth", "data", "config", "role", "navigation", "environment", "state"
    ] = "state"
    required_role: Optional[str] = Field(default=None, max_length=80)
    required_config: dict[str, Any] = Field(default_factory=dict)


class TestData(BaseModel):
    """Synthetic test data and secret references (never real credentials or PII)."""

    data_id: Optional[str] = Field(default=None, max_length=64)
    label: Optional[str] = Field(default=None, max_length=120)
    is_synthetic: bool = True
    inputs: dict[str, Any] = Field(default_factory=dict)
    secret_refs: list[SecretReference] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)

    @field_validator("inputs")
    @classmethod
    def _reject_raw_credentials(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _validate_no_raw_secrets(v, context="TestData.inputs")

    def to_redacted_dict(self) -> dict[str, Any]:
        return redact_sensitive_data(self.model_dump(mode="json"))


class ExpectedResult(BaseModel):
    """Verifiable expected outcome for a functional test case."""

    expected_id: Optional[str] = Field(default=None, max_length=64)
    summary: str = Field(..., min_length=3, max_length=1000)
    outcome_type: Literal[
        "ui_state",
        "api_response",
        "validation_error",
        "navigation",
        "business_state",
        "persistence",
        "security",
    ] = "business_state"
    assertions: list[dict[str, Any]] = Field(default_factory=list)
    expected_status_codes: list[int] = Field(default_factory=list)
    expected_url_pattern: Optional[str] = Field(default=None, max_length=512)


class TestStep(BaseModel):
    """Single ordered, Playwright-independent action step within a functional workflow."""

    step_number: int = Field(..., ge=1)
    action: str = Field(..., min_length=2, max_length=80)
    scope: Literal["frontend", "backend", "workflow"] = "workflow"
    description: str = Field(..., min_length=2, max_length=500)
    target: Optional[str] = Field(default=None, max_length=512)
    endpoint_method: Optional[
        Literal["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
    ] = None
    input_data: dict[str, Any] = Field(default_factory=dict)
    secret_refs: list[SecretReference] = Field(default_factory=list)
    expected_outcome: str = Field(..., min_length=2, max_length=500)
    assertions: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("input_data")
    @classmethod
    def _reject_raw_credentials(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _validate_no_raw_secrets(v, context="TestStep.input_data")


class TestDependency(BaseModel):
    """Explicit dependency on another test case, setup step, auth profile, or fixture."""

    dependency_type: Literal[
        "test_case", "setup_step", "fixture", "auth_profile", "seed_data"
    ] = "test_case"
    target_id: str = Field(..., min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=300)
    required_outcome: Literal["PASSED", "COMPLETED"] = "PASSED"


class FunctionalTestExecutionRecord(BaseModel):
    """Execution outcome record kept strictly separate from FunctionalTestCase definitions."""

    test_case_id: str = Field(..., pattern=r"^[A-Z][A-Z0-9_-]{1,63}$")
    execution_state: Literal[
        "QUEUED", "RUNNING", "COMPLETED", "CANCELLED", "EXECUTION_ERROR"
    ]
    functional_outcome: Literal[
        "PASSED", "PASSED_WITH_WARNINGS", "FAILED", "INCONCLUSIVE"
    ]
    actual_result: Optional[str] = None
    duration_ms: int = Field(default=0, ge=0)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    error_message: Optional[str] = None

    def to_redacted_dict(self) -> dict[str, Any]:
        return redact_sensitive_data(self.model_dump(mode="json"))


class FunctionalTestCase(BaseModel):
    """Versioned, Playwright-independent Functional Test Scenario definition."""

    schema_version: str = Field(
        default=FUNCTIONAL_SCENARIO_SCHEMA_VERSION,
        pattern=r"^\d+\.\d+$",
    )
    test_case_id: str = Field(..., pattern=r"^[A-Z][A-Z0-9_-]{1,63}$")
    module: str = Field(..., min_length=2, max_length=100)
    feature: str = Field(..., min_length=2, max_length=120)
    title: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=5)
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    test_type: Literal[
        "positive",
        "negative",
        "boundary",
        "workflow",
        "e2e",
        "security",
        "accessibility",
        "regression",
    ] = "positive"
    execution_scope: Literal["frontend", "backend", "combined"] = "frontend"
    user_role: Optional[str] = Field(default=None, max_length=80)
    configuration: dict[str, Any] = Field(default_factory=dict)
    is_destructive: bool = False
    preconditions: list[TestPrecondition] = Field(default_factory=list)
    steps: list[TestStep] = Field(..., min_length=1)
    test_data: Optional[TestData] = None
    expected_results: list[ExpectedResult] = Field(..., min_length=1)
    dependencies: list[TestDependency] = Field(default_factory=list)
    capability_id: Optional[str] = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,63}$")
    source_discovery_refs: list[dict[str, Any]] = Field(default_factory=list)
    rag_metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_structure(self) -> "FunctionalTestCase":
        numbers = [s.step_number for s in self.steps]
        if len(numbers) != len(set(numbers)):
            raise ValueError("TestStep step_number values must be unique.")
        if numbers != sorted(numbers):
            raise ValueError("TestStep items must be ordered by ascending step_number.")
        for dep in self.dependencies:
            if dep.dependency_type == "test_case" and dep.target_id == self.test_case_id:
                raise ValueError(
                    f"Test case '{self.test_case_id}' cannot depend on itself."
                )
        return self

    @property
    def runs_as_api(self) -> bool:
        """Whether ApiExecutor runs this case; mixed combined cases belong to the browser module."""
        return self.execution_scope == "backend" or (
            self.execution_scope == "combined" and all(s.scope == "backend" for s in self.steps)
        )

    def _structured_step(self, step: TestStep) -> dict[str, Any]:
        """Serialize a step with every field, plus the executor fields a browser step will run with."""
        data = step.model_dump(mode="json", exclude_none=True)
        if step.scope != "frontend":
            return data
        try:
            return {**data, **canonical_step(data, f"step {step.step_number}")}
        except BrowserScenarioError:
            # Keep the step as written: execution reports exactly why it cannot run.
            return data

    def to_structured_definition(self) -> dict[str, Any]:
        """Serialize into a dict compatible with existing TestCase.structured_definition JSON storage."""
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "test_case_id": self.test_case_id,
            "priority": self.priority,
            "preconditions": [p.description for p in self.preconditions],
            "steps": [self._structured_step(s) for s in self.steps],
            "functional_scenario": self.model_dump(mode="json"),
        }
        if self.runs_as_api:
            # One call is stored as `request` + `assertions`, the form that reviewers edit and ApiExecutor
            # runs. Several calls stay in `steps`. A scenario that cannot be translated is kept as
            # written: review and execution report exactly why it cannot run.
            try:
                calls = functional_calls(payload["steps"], payload["functional_scenario"]["expected_results"])
            except ApiScenarioError:
                calls = []
            if len(calls) == 1:
                payload["request"], payload["assertions"] = calls[0].request, calls[0].assertions
        if isinstance(self.configuration.get("checks"), dict):
            payload["checks"] = dict(self.configuration["checks"])
        if self.rag_metadata:
            payload["rag_metadata"] = dict(self.rag_metadata)
        return payload

    @classmethod
    def from_structured_definition(cls, data: dict[str, Any]) -> "FunctionalTestCase":
        """Deserialize from TestCase.structured_definition (supports v2 functional_scenario or v1 legacy)."""
        if isinstance(data.get("functional_scenario"), dict):
            return cls.model_validate(data["functional_scenario"])
        # Legacy v1 structured_definition fallback
        if "request" in data:
            return functional_case_from_backend(
                {
                    "test_case_id": data.get("test_case_id", "BE-001"),
                    "title": data.get("title") or f"Legacy Backend Case {data.get('test_case_id', 'BE-001')}",
                    "description": data.get("description") or "Converted legacy backend structured_definition",
                    "category": data.get("category", "functional"),
                    "priority": data.get("priority", "P2"),
                    "severity": data.get("severity", "medium"),
                    "is_destructive": bool(data.get("is_destructive", False)),
                    "preconditions": data.get("preconditions") or [],
                    "request": data["request"],
                    "assertions": data.get("assertions") or {},
                    "expected_result": data.get("expected_result") or "Expected API response",
                    "rag_metadata": data.get("rag_metadata") or {},
                }
            )
        return functional_case_from_frontend(
            {
                "test_case_id": data.get("test_case_id", "FE-001"),
                "title": data.get("title") or f"Legacy Frontend Case {data.get('test_case_id', 'FE-001')}",
                "description": data.get("description") or "Converted legacy frontend structured_definition",
                "category": data.get("category", "functional"),
                "priority": data.get("priority", "P2"),
                "severity": data.get("severity", "medium"),
                "target_route": data.get("start_url") or "/",
                "preconditions": data.get("preconditions") or [],
                "steps": data.get("steps") or [{"action": "navigate", "url": data.get("start_url") or "/"}],
                "expected_result": data.get("expected_result") or "Expected UI outcome",
                "checks": data.get("checks") or {},
                "rag_metadata": data.get("rag_metadata") or {},
            }
        )

    def to_redacted_dict(self) -> dict[str, Any]:
        return redact_sensitive_data(self.model_dump(mode="json"))


class FunctionalTestSuite(BaseModel):
    """Versioned collection of FunctionalTestCase definitions with dependency cycle checks."""

    schema_version: str = Field(
        default=FUNCTIONAL_SCENARIO_SCHEMA_VERSION,
        pattern=r"^\d+\.\d+$",
    )
    suite_id: str = Field(..., min_length=2, max_length=128)
    project_id: Optional[int] = Field(default=None, ge=1)
    name: str = Field(..., min_length=2, max_length=200)
    description: str = Field(default="", max_length=1000)
    capability_id: Optional[str] = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,63}$")
    test_cases: list[FunctionalTestCase] = Field(..., min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_suite_graph(self) -> "FunctionalTestSuite":
        ids = [tc.test_case_id for tc in self.test_cases]
        if len(ids) != len(set(ids)):
            raise ValueError("FunctionalTestSuite contains duplicate test_case_id values.")

        adj: dict[str, list[str]] = {
            tc.test_case_id: [
                d.target_id for d in tc.dependencies if d.dependency_type == "test_case"
            ]
            for tc in self.test_cases
        }
        visiting: set[str] = set()
        visited: set[str] = set()

        def _dfs(node: str) -> None:
            if node in visited:
                return
            if node in visiting:
                raise ValueError(f"Circular test_case dependency detected involving '{node}'.")
            visiting.add(node)
            for nxt in adj.get(node, []):
                if nxt in adj:
                    _dfs(nxt)
            visiting.remove(node)
            visited.add(node)

        for tid in ids:
            _dfs(tid)
        return self

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, raw: str) -> "FunctionalTestSuite":
        return cls.model_validate_json(raw)

    def to_redacted_dict(self) -> dict[str, Any]:
        return redact_sensitive_data(self.model_dump(mode="json"))


def _map_category_to_test_type(category: str) -> str:
    low = (category or "").lower()
    if any(k in low for k in ("neg", "invalid", "error")):
        return "negative"
    if "bound" in low:
        return "boundary"
    if "sec" in low or "auth" in low:
        return "security"
    if "access" in low or "wcag" in low:
        return "accessibility"
    if "work" in low or "e2e" in low:
        return "workflow"
    return "positive"


def functional_case_from_frontend(
    case: FrontendGeneratedCase | dict[str, Any],
    *,
    module: str = "frontend",
    feature: str = "ui_workflow",
    capability_id: str | None = None,
) -> FunctionalTestCase:
    """Convert an existing FrontendGeneratedCase (or dict) into FunctionalTestCase."""
    raw = case.model_dump(mode="json") if isinstance(case, FrontendGeneratedCase) else dict(case)
    raw_steps = raw.get("steps") or []
    steps: list[TestStep] = []
    for idx, st in enumerate(raw_steps, start=1):
        st_dict = dict(st)
        target_key = "selector" if st_dict.get("selector") else "url"
        target = st_dict.get(target_key)
        if not target and st_dict.get("action") == "navigate":
            target = raw.get("target_route")
        # Keep every other field (locators, expected text, ...): the step is executed from this record.
        inp: dict[str, Any] = {
            k: redact_sensitive_data(v)
            for k, v in st_dict.items()
            if k not in ("action", target_key) and v is not None and v != []
        }
        steps.append(
            TestStep(
                step_number=idx,
                action=str(st_dict.get("action") or "navigate"),
                scope="frontend",
                description=f"Perform {st_dict.get('action', 'step')} on {target or 'page'}",
                target=str(target) if target else None,
                input_data=inp,
                expected_outcome=str(
                    st_dict.get("expected_value")
                    or st_dict.get("text")
                    or raw.get("expected_result")
                    or "Step succeeds"
                ),
            )
        )

    rag_meta = raw.get("rag_metadata") or {}
    if not rag_meta and raw.get("rag_used"):
        rag_meta = {
            "rag_used": raw.get("rag_used", False),
            "rag_retrieval_method": raw.get("rag_retrieval_method"),
            "rag_attribution": raw.get("rag_attribution") or [],
            "rag_confidence": raw.get("rag_confidence"),
            "assumptions": raw.get("assumptions") or [],
        }

    return FunctionalTestCase(
        test_case_id=str(raw.get("test_case_id") or "FE-001"),
        module=module,
        feature=feature,
        title=str(raw.get("title") or "Frontend Test Case"),
        description=str(raw.get("description") or raw.get("title") or "Frontend test case"),
        priority=raw.get("priority", "P2"),
        severity=raw.get("severity", "medium"),
        test_type=_map_category_to_test_type(str(raw.get("category", ""))),  # type: ignore[arg-type]
        execution_scope="frontend",
        configuration={"checks": dict(raw["checks"])} if raw.get("checks") else {},
        preconditions=[TestPrecondition(description=str(p)) for p in (raw.get("preconditions") or []) if str(p).strip()],
        steps=steps,
        expected_results=[
            ExpectedResult(
                summary=str(raw.get("expected_result") or "Expected UI outcome"),
                outcome_type="ui_state",
            )
        ],
        capability_id=capability_id,
        source_discovery_refs=[{"type": "route", "target_route": raw.get("target_route", "/")}]
        if raw.get("target_route")
        else [],
        rag_metadata=rag_meta,
    )


def functional_case_from_backend(
    case: BackendGeneratedCase | dict[str, Any],
    *,
    module: str = "backend",
    feature: str = "api_endpoint",
    capability_id: str | None = None,
) -> FunctionalTestCase:
    """Convert an existing BackendGeneratedCase (or dict) into FunctionalTestCase."""
    raw = case.model_dump(mode="json") if isinstance(case, BackendGeneratedCase) else dict(case)
    req = dict(raw.get("request") or {})
    assertions = dict(raw.get("assertions") or {})
    # A missing method or path stays missing: execution reports it instead of requesting something else.
    method = str(req.pop("method", None) or "").upper() or None
    path = str(req.pop("path", None) or "").strip() or None
    step_inputs = redact_request_definition({k: v for k, v in req.items() if v is not None and (k == "body" or v)})
    assertions = redact_request_definition(assertions)

    steps = [
        TestStep(
            step_number=1,
            action="api_request",
            scope="backend",
            description=f"Send {method or 'unspecified'} request to {path or 'an unspecified endpoint'}",
            target=redact_request_definition(path),
            endpoint_method=method,  # type: ignore[arg-type]
            input_data=step_inputs,
            expected_outcome=str(raw.get("expected_result") or "Expected API response"),
            assertions=[assertions] if assertions else [],
        )
    ]

    rag_meta = raw.get("rag_metadata") or {}
    if not rag_meta and raw.get("rag_used"):
        rag_meta = {
            "rag_used": raw.get("rag_used", False),
            "rag_retrieval_method": raw.get("rag_retrieval_method"),
            "rag_attribution": raw.get("rag_attribution") or [],
            "rag_confidence": raw.get("rag_confidence"),
            "assumptions": raw.get("assumptions") or [],
        }

    return FunctionalTestCase(
        test_case_id=str(raw.get("test_case_id") or "BE-001"),
        module=module,
        feature=feature,
        title=str(raw.get("title") or "Backend API Test Case"),
        description=str(raw.get("description") or raw.get("title") or "Backend API test case"),
        priority=raw.get("priority", "P2"),
        severity=raw.get("severity", "medium"),
        test_type=_map_category_to_test_type(str(raw.get("category", ""))),  # type: ignore[arg-type]
        execution_scope="backend",
        is_destructive=bool(raw.get("is_destructive") or method == "DELETE"),
        preconditions=[TestPrecondition(description=str(p)) for p in (raw.get("preconditions") or []) if str(p).strip()],
        steps=steps,
        expected_results=[
            ExpectedResult(
                summary=str(raw.get("expected_result") or "Expected API response"),
                outcome_type="api_response",
                expected_status_codes=[int(c) for c in (assertions.get("expected_status_codes") or [])],
                assertions=[assertions] if assertions else [],
            )
        ],
        capability_id=capability_id,
        source_discovery_refs=[{"type": "endpoint", "method": method, "path": redact_request_definition(path)}],
        rag_metadata=rag_meta,
    )


def functional_case_from_test_case_record(record: Any) -> FunctionalTestCase:
    """Convert an existing SQLAlchemy TestCase (or compatible object) into FunctionalTestCase."""
    sdef = dict(getattr(record, "structured_definition", None) or {})
    if isinstance(sdef.get("functional_scenario"), dict):
        return FunctionalTestCase.model_validate(sdef["functional_scenario"])

    enriched = {
        **sdef,
        "title": getattr(record, "title", None) or sdef.get("title"),
        "description": getattr(record, "description", None) or sdef.get("description"),
        "category": getattr(record, "category", None) or sdef.get("category", "functional"),
        "severity": getattr(record, "severity", None) or sdef.get("severity", "medium"),
        "is_destructive": bool(getattr(record, "is_destructive", False)),
        "expected_result": getattr(record, "expected_result", None) or sdef.get("expected_result"),
    }
    if getattr(record, "module_type", None) == "backend" or "request" in sdef:
        return functional_case_from_backend(enriched)
    enriched.setdefault("target_route", getattr(record, "target_identifier", None) or sdef.get("start_url") or "/")
    return functional_case_from_frontend(enriched)
