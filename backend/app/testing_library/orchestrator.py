import logging
import re
import time
import uuid
from collections import Counter
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.models.discovery import DiscoveredEndpoint
from app.services.crawl_batches import pages_of_batch
from app.models.project import Project
from app.security.redaction import redact_request_definition, redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.testing_library.capabilities.login_testing import _extract_auth_observations
from app.testing_library.capabilities.security_testing import _extract_security_observations
from app.testing_library.contracts import (
    CapabilityDiscoveryInput,
    CapabilityDiscoveryResult,
    CapabilityGenerationInput,
    CapabilityGenerationResult,
    CapabilityValidationResult,
    TestingCapability,
)
from app.testing_library.registry import CapabilityNotFoundError, CapabilityRegistry
from app.testing_library.scenario_model import (
    ExpectedResult,
    FunctionalTestCase,
    TestData,
    TestPrecondition,
    TestStep,
    functional_case_from_backend,
    functional_case_from_frontend,
)

logger = logging.getLogger(__name__)

_SIGNUP_HINT_RE = re.compile(r"(signup|sign-up|register|create.?account|join)", re.IGNORECASE)
_SENSITIVE_FIELD_RE = re.compile(r"(password|passwd|otp|secret|token|api_key|access_key)", re.IGNORECASE)


class CapabilityOrchestrationRequest(BaseModel):
    """Input request for capability-driven discovery, scenario generation, and unified test planning."""

    project_id: int = Field(..., ge=1)
    target_url: str = Field(..., min_length=1, max_length=1024)
    mode: Literal["auto", "explicit"] = "auto"
    selected_capabilities: list[str] = Field(default_factory=list)
    include_security_testing: bool = False
    security_authorized: bool = False
    max_cases_per_capability: int = Field(default=10, ge=1, le=50)
    focus: Optional[str] = Field(default=None, max_length=255)
    use_ai: bool = False
    rag_enabled: Optional[bool] = None
    allow_local: bool = False
    roles: list[str] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    auth_profile_id: Optional[int] = Field(default=None, ge=1)
    auth_summary: Optional[dict[str, Any]] = None
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("auth_summary")
    @classmethod
    def _redact_auth_summary(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return redact_sensitive_data(v) if v is not None else None


class CapabilityPlanItem(BaseModel):
    """Per-capability planning, validation, and attribution summary."""

    capability_id: str
    module_type: Literal["frontend", "backend", "combined"]
    selection_reason: str
    discovery_summary: dict[str, Any] = Field(default_factory=dict)
    generated_count: int = 0
    valid_count: int = 0
    rejected_count: int = 0
    approval_required: bool = True
    requires_destructive_confirmation: bool = False
    functional_cases: list[FunctionalTestCase] = Field(default_factory=list)
    raw_scenarios: list[dict[str, Any]] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)
    latency_ms: int = 0
    error: Optional[str] = None


class UnifiedTestPlan(BaseModel):
    """Normalized, non-executing test plan aggregating scenarios across selected capabilities."""

    plan_id: str
    project_id: int
    target_url: str
    approval_required: bool = True
    execution_engines_required: list[Literal["frontend", "backend"]] = Field(default_factory=list)
    combined_workflow_warnings: list[str] = Field(default_factory=list)
    test_cases: list[FunctionalTestCase] = Field(default_factory=list)
    capability_items: list[CapabilityPlanItem] = Field(default_factory=list)
    module_counts: dict[str, int] = Field(default_factory=dict)
    feature_counts: dict[str, int] = Field(default_factory=dict)
    category_counts: dict[str, int] = Field(default_factory=dict)


class CapabilityOrchestrationResult(BaseModel):
    """Complete orchestration planning result with selection rationale, coverage, and RAG metadata."""

    plan: UnifiedTestPlan
    selected_capabilities: list[str] = Field(default_factory=list)
    selection_reasons: dict[str, str] = Field(default_factory=dict)
    skipped_capabilities: dict[str, str] = Field(default_factory=dict)
    discovery_summaries: dict[str, dict[str, Any]] = Field(default_factory=dict)
    duplicate_warnings: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    manual_confirmations_required: list[str] = Field(default_factory=list)
    validation_failures: list[str] = Field(default_factory=list)
    capability_errors: dict[str, str] = Field(default_factory=dict)
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    generation_latency_ms: int = 0
    token_usage: Optional[dict[str, Any]] = None
    approval_required: bool = True

    def to_redacted_dict(self) -> dict[str, Any]:
        return redact_sensitive_data(self.model_dump(mode="json"))


def _normalize_id(raw_id: str, fallback_prefix: str, idx: int) -> str:
    cleaned = re.sub(r"[^A-Z0-9_-]", "-", str(raw_id or "").upper()).strip("-_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"{fallback_prefix}-{idx:03d}"
    return cleaned[:64]


def _redact_raw_scenarios(scenarios: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Redact raw scenarios, keeping API requests and assertions executable: the bridge stores them."""
    return [
        {
            k: redact_request_definition(v) if k in ("request", "assertions") else redact_sensitive_data({k: v})[k]
            for k, v in raw.items()
        }
        for raw in scenarios
    ]


def _functional_case_from_auto_signup(
    raw: dict[str, Any],
    *,
    idx: int,
    target_url: str,
) -> FunctionalTestCase:
    """Convert an AutoSignupScenario dict into FunctionalTestCase without losing metadata or leaking secrets."""
    raw_id = str(raw.get("scenario_id") or f"AS-{idx:03d}")
    tc_id = _normalize_id(raw_id, "AS", idx)
    sensitive_names = set(raw.get("sensitive_fields") or [])
    safe_inputs: dict[str, Any] = {}
    for k, v in (raw.get("field_values") or {}).items():
        if k in sensitive_names or _SENSITIVE_FIELD_RE.search(k):
            safe_inputs[k] = "{{SYNTHETIC_SECRET}}"
        else:
            safe_inputs[k] = redact_sensitive_data(v)

    steps: list[TestStep] = [
        TestStep(
            step_number=1,
            action="navigate",
            scope="frontend",
            description=f"Open signup page '{target_url}'",
            target=target_url,
            expected_outcome="Signup form renders",
        ),
        TestStep(
            step_number=2,
            action="submit_signup_form",
            scope="frontend",
            description=str(raw.get("description") or "Submit signup scenario"),
            target=target_url,
            input_data=safe_inputs,
            expected_outcome=str(raw.get("expected_outcome") or "Expected signup outcome"),
        ),
    ]
    category = "positive" if raw.get("category") == "positive" else "negative"
    return FunctionalTestCase(
        test_case_id=tc_id,
        module="onboarding",
        feature="auto_signup",
        title=str(raw.get("description") or f"Auto Signup Scenario {tc_id}")[:255],
        description=str(raw.get("description") or f"Auto Signup {category} scenario"),
        priority="P1",
        severity="high" if category == "positive" else "medium",
        test_type=category,  # type: ignore[arg-type]
        execution_scope="frontend",
        preconditions=[
            TestPrecondition(description=str(p))
            for p in (raw.get("execution_prerequisites") or ["Authorized signup environment"])
            if str(p).strip()
        ],
        steps=steps,
        test_data=TestData(
            data_id=raw.get("dataset_id"),
            is_synthetic=True,
            inputs=safe_inputs,
        ),
        expected_results=[
            ExpectedResult(
                summary=str(raw.get("expected_outcome") or "Expected signup validation or creation"),
                outcome_type="validation_error" if category == "negative" else "business_state",
            )
        ],
        capability_id="auto_signup",
        source_discovery_refs=[
            {
                "type": "auto_signup",
                "outcome_classification": raw.get("outcome_classification"),
                "is_multistep": bool(raw.get("is_multistep", False)),
                "total_steps": int(raw.get("total_steps", 1)),
            }
        ],
    )


def _detect_signup_surface(pages: list[dict[str, Any]]) -> bool:
    for p in pages:
        route = str(p.get("route_path") or "")
        title = str(p.get("title") or "")
        if _SIGNUP_HINT_RE.search(f"{route} {title}"):
            ie = p.get("interactive_elements") if isinstance(p.get("interactive_elements"), dict) else {}
            if ie.get("forms"):
                return True
        ie = p.get("interactive_elements") if isinstance(p.get("interactive_elements"), dict) else {}
        for form in ie.get("forms") or []:
            if not isinstance(form, dict):
                continue
            blob = f"{form.get('id', '')} {form.get('action', '')}"
            if _SIGNUP_HINT_RE.search(blob):
                return True
    return False


def _detect_form_surface(pages: list[dict[str, Any]]) -> bool:
    for p in pages:
        ie = p.get("interactive_elements") if isinstance(p.get("interactive_elements"), dict) else {}
        if ie.get("forms") or ie.get("standalone_inputs"):
            return True
    return False


class CapabilityOrchestrator:
    """Coordinates capability discovery, selection, scenario generation, validation, and unified planning."""

    def __init__(
        self,
        registry: CapabilityRegistry,
        *,
        db: Session | None = None,
    ) -> None:
        self.registry = registry
        self.db = db

    def _resolve_project(self, req: CapabilityOrchestrationRequest) -> Project | None:
        proj = req.options.get("project")
        if proj is not None:
            return proj
        if self.db is not None:
            return self.db.query(Project).filter(Project.id == req.project_id).first()
        return None

    def _load_shared_observations(
        self,
        req: CapabilityOrchestrationRequest,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        raw_pages = list(req.options.get("pages") or [])
        raw_endpoints = list(req.options.get("endpoints") or [])

        if not raw_pages and self.db is not None:
            raw_pages = pages_of_batch(self.db, req.project_id)
        if not raw_endpoints and self.db is not None:
            raw_endpoints = (
                self.db.query(DiscoveredEndpoint)
                .filter(DiscoveredEndpoint.project_id == req.project_id)
                .order_by(DiscoveredEndpoint.id.asc())
                .all()
            )

        pages: list[dict[str, Any]] = []
        for p in raw_pages:
            if isinstance(p, dict):
                pages.append(redact_sensitive_data(p))
            else:
                pages.append(
                    {
                        "route_path": getattr(p, "route_path", "/"),
                        "url": redact_url(str(getattr(p, "url", "") or "")),
                        "title": getattr(p, "title", None),
                        "requires_auth": bool(getattr(p, "requires_auth", False)),
                        "interactive_elements": redact_sensitive_data(getattr(p, "interactive_elements", None) or {}),
                        "navigation_links": list(getattr(p, "navigation_links", None) or []),
                    }
                )

        endpoints: list[dict[str, Any]] = []
        for ep in raw_endpoints:
            if isinstance(ep, dict):
                endpoints.append(redact_sensitive_data(ep))
            else:
                endpoints.append(
                    {
                        "method": str(getattr(ep, "method", "GET")).upper(),
                        "path": str(getattr(ep, "path", "/")),
                        "summary": getattr(ep, "summary", None),
                        "auth_required": bool(getattr(ep, "auth_required", False)),
                        "is_destructive": bool(getattr(ep, "is_destructive", False)),
                        "request_schema": redact_sensitive_data(getattr(ep, "request_schema", None)),
                        "response_schema": redact_sensitive_data(getattr(ep, "response_schema", None)),
                    }
                )
        return pages, endpoints

    def _select_capabilities(
        self,
        req: CapabilityOrchestrationRequest,
        pages: list[dict[str, Any]],
        endpoints: list[dict[str, Any]],
    ) -> tuple[list[str], dict[str, str], dict[str, str]]:
        registered_ids = [m.capability_id for m in self.registry.list_all()]
        selected: list[str] = []
        reasons: dict[str, str] = {}
        skipped: dict[str, str] = {}

        if req.mode == "explicit":
            if not req.selected_capabilities:
                raise ValueError("Explicit mode requires at least one capability_id in selected_capabilities.")
            for cid in req.selected_capabilities:
                if cid == "security_testing" and not req.security_authorized:
                    skipped[cid] = "Security testing requires explicit authorization (security_authorized=True)."
                    continue
                if not self.registry.is_registered(cid):
                    skipped[cid] = f"Capability '{cid}' is not registered."
                    continue
                if cid not in selected:
                    selected.append(cid)
                    reasons[cid] = "Explicitly selected by caller."
            for cid in registered_ids:
                if cid not in selected and cid not in skipped:
                    skipped[cid] = "Not included in explicit selected_capabilities."
            return selected, reasons, skipped

        # Automatic capability selection based on actual discovered observations
        has_signup = _detect_signup_surface(pages)
        auth_obs = _extract_auth_observations(pages)
        has_forms = _detect_form_surface(pages)
        has_api = len(endpoints) > 0
        sec_obs = _extract_security_observations(pages, endpoints, req.options)
        has_sec_surface = bool(
            sec_obs["auth_protected_routes"]
            or sec_obs["auth_required_endpoints"]
            or sec_obs["csrf_controls"]
            or sec_obs["response_headers_observed"]
            or sec_obs["cookies_observed"]
            or sec_obs["cors_observed"]
            or pages
            or endpoints
        )

        rules = {
            "auto_signup": (has_signup, "Signup route/form controls discovered.", "No signup form discovered."),
            "login_testing": (
                bool(auth_obs["has_login_form"] or auth_obs["protected_routes"]),
                "Login controls or protected routes discovered.",
                "No login form or protected routes discovered.",
            ),
            "form_testing": (has_forms, "Interactive form/input controls discovered.", "No form controls discovered."),
            "api_testing": (has_api, f"{len(endpoints)} API endpoint(s) discovered.", "No API endpoints discovered."),
        }

        for cid in registered_ids:
            if cid == "security_testing":
                if req.include_security_testing and req.security_authorized and has_sec_surface:
                    selected.append(cid)
                    reasons[cid] = "Explicitly enabled and authorized with security-relevant observations."
                else:
                    skipped[cid] = (
                        "Security testing requires explicit enablement and authorization "
                        "(include_security_testing=True, security_authorized=True)."
                    )
                continue
            if cid in rules:
                matched, yes_msg, no_msg = rules[cid]
                if matched:
                    selected.append(cid)
                    reasons[cid] = yes_msg
                else:
                    skipped[cid] = no_msg
            else:
                skipped[cid] = "No automatic selection rule matched discovered surface."

        return selected, reasons, skipped

    def _normalize_scenarios(
        self,
        capability_id: str,
        raw_scenarios: list[dict[str, Any]],
        *,
        target_url: str,
    ) -> list[FunctionalTestCase]:
        normalized: list[FunctionalTestCase] = []
        for idx, raw in enumerate(raw_scenarios, start=1):
            if capability_id in ("login_testing", "security_testing") or (
                isinstance(raw, dict) and "steps" in raw and "expected_results" in raw
            ):
                tc = FunctionalTestCase.model_validate(raw)
                if not tc.capability_id:
                    tc = tc.model_copy(update={"capability_id": capability_id})
                normalized.append(tc)
            elif capability_id == "auto_signup":
                normalized.append(_functional_case_from_auto_signup(raw, idx=idx, target_url=target_url))
            elif capability_id == "api_testing":
                normalized.append(functional_case_from_backend(raw, capability_id="api_testing"))
            elif capability_id == "form_testing":
                normalized.append(functional_case_from_frontend(raw, capability_id="form_testing"))
            else:
                normalized.append(functional_case_from_frontend(raw, capability_id=capability_id))
        return normalized

    def plan(self, req: CapabilityOrchestrationRequest) -> CapabilityOrchestrationResult:
        """Execute discovery -> selection -> generation -> validation -> unified plan (never executes tests)."""
        t0 = time.monotonic()
        project = self._resolve_project(req)
        allowed_domains = getattr(project, "allowed_domains", None) if project is not None else None
        validated_url = validate_target_url(
            req.target_url, allowed_domains=allowed_domains, allow_local=req.allow_local
        )

        pages, endpoints = self._load_shared_observations(req)
        selected, selection_reasons, skipped_capabilities = self._select_capabilities(
            req, pages, endpoints
        )

        plan_items: list[CapabilityPlanItem] = []
        discovery_summaries: dict[str, dict[str, Any]] = {}
        capability_errors: dict[str, str] = {}
        validation_failures: list[str] = []
        all_assumptions: list[str] = []
        manual_confirmations: list[str] = []
        rag_attributions: list[dict[str, Any]] = []
        rag_confidences: list[float] = []
        rag_methods: list[str] = []
        rag_used_any = False

        if not req.business_rules:
            all_assumptions.append(
                "Explicit business rules were not provided; expected business outcomes require manual confirmation."
            )
            manual_confirmations.append(
                "Review generated scenarios and approve expected business outcomes before execution."
            )

        for cid in selected:
            cap_t0 = time.monotonic()
            try:
                cap: TestingCapability = self.registry.get(cid)
            except CapabilityNotFoundError as exc:
                err_msg = str(exc)
                capability_errors[cid] = err_msg
                continue

            disc_options = {
                **req.options,
                "project": project,
                "allow_local": req.allow_local,
                "roles": req.roles,
            }
            if pages and "pages" not in disc_options and cid != "auto_signup":
                disc_options["pages"] = pages
            if endpoints and "endpoints" not in disc_options:
                disc_options["endpoints"] = endpoints

            try:
                disc_res: CapabilityDiscoveryResult = cap.discover(
                    CapabilityDiscoveryInput(
                        project_id=req.project_id,
                        target_url=validated_url,
                        auth_profile_id=req.auth_profile_id,
                        auth_summary=req.auth_summary,
                        options=disc_options,
                    )
                )
                discovery_summaries[cid] = {
                    "target_url": redact_url(disc_res.target_url),
                    "metadata": redact_sensitive_data(disc_res.metadata),
                    "warnings": list(disc_res.warnings),
                }

                gen_res: CapabilityGenerationResult = cap.generate_scenarios(
                    CapabilityGenerationInput(
                        project_id=req.project_id,
                        discovery_result=disc_res,
                        max_cases=req.max_cases_per_capability,
                        focus=req.focus,
                        use_ai=req.use_ai,
                        rag_enabled=req.rag_enabled,
                        auth_summary=req.auth_summary,
                        options={
                            **req.options,
                            "project": project,
                            "endpoints": endpoints,
                            "roles": req.roles,
                            "business_rules": req.business_rules,
                        },
                    )
                )

                val_res: CapabilityValidationResult = cap.validate(
                    gen_res.scenarios,
                    disc_res,
                )
                valid_raw = val_res.valid_scenarios or []
                norm_cases = self._normalize_scenarios(
                    cid, valid_raw, target_url=disc_res.target_url
                )

                if val_res.errors:
                    validation_failures.extend(f"[{cid}] {e}" for e in val_res.errors)

                if gen_res.rag_used:
                    rag_used_any = True
                    if gen_res.rag_retrieval_method:
                        rag_methods.append(gen_res.rag_retrieval_method)
                    rag_attributions.extend(gen_res.rag_attribution)
                    if gen_res.rag_confidence is not None:
                        rag_confidences.append(gen_res.rag_confidence)

                for a in gen_res.assumptions:
                    if a not in all_assumptions:
                        all_assumptions.append(a)

                plan_items.append(
                    CapabilityPlanItem(
                        capability_id=cid,
                        module_type=cap.metadata.module_type,
                        selection_reason=selection_reasons.get(cid, ""),
                        discovery_summary=discovery_summaries[cid],
                        generated_count=len(gen_res.scenarios),
                        valid_count=len(norm_cases),
                        rejected_count=len(val_res.rejected_scenarios),
                        approval_required=True,
                        requires_destructive_confirmation=any(c.is_destructive for c in norm_cases),
                        functional_cases=norm_cases,
                        raw_scenarios=_redact_raw_scenarios(valid_raw),
                        validation_errors=list(val_res.errors),
                        warnings=list(gen_res.warnings) + list(val_res.warnings),
                        rag_used=gen_res.rag_used,
                        rag_retrieval_method=gen_res.rag_retrieval_method,
                        rag_attribution=list(gen_res.rag_attribution),
                        rag_confidence=gen_res.rag_confidence,
                        assumptions=list(gen_res.assumptions),
                        latency_ms=max(0, int((time.monotonic() - cap_t0) * 1000)),
                    )
                )
            except Exception as exc:
                safe_err = str(redact_sensitive_data(str(exc)))
                logger.warning("Capability '%s' planning failed in isolation: %s", cid, safe_err)
                capability_errors[cid] = safe_err
                plan_items.append(
                    CapabilityPlanItem(
                        capability_id=cid,
                        module_type=cap.metadata.module_type,
                        selection_reason=selection_reasons.get(cid, ""),
                        discovery_summary=discovery_summaries.get(cid, {}),
                        approval_required=True,
                        latency_ms=max(0, int((time.monotonic() - cap_t0) * 1000)),
                        error=safe_err,
                    )
                )

        # Cross-capability deduplication & ID uniqueness
        unified_cases: list[FunctionalTestCase] = []
        duplicate_warnings: list[str] = []
        seen_ids: set[str] = set()
        seen_sigs: dict[tuple[str, str, tuple[str, ...]], str] = {}

        for item in plan_items:
            for tc in item.functional_cases:
                tc_id = tc.test_case_id
                if tc_id in seen_ids:
                    tc_id = f"{item.capability_id.upper()[:6]}-{tc_id}"[:64]
                    if tc_id in seen_ids:
                        tc_id = f"{tc_id[:55]}-{len(seen_ids) + 1:03d}"
                    tc = tc.model_copy(update={"test_case_id": tc_id})
                seen_ids.add(tc_id)

                targets = tuple(sorted(st.target.strip() for st in tc.steps if st.target))
                sig = (tc.title.strip().lower(), tc.execution_scope, targets)
                if sig in seen_sigs:
                    duplicate_warnings.append(
                        f"Cross-capability near-duplicate: '{tc.test_case_id}' ({item.capability_id}) matches '{seen_sigs[sig]}'."
                    )
                else:
                    seen_sigs[sig] = tc.test_case_id
                unified_cases.append(tc)

        # Engine requirements & combined workflow checks
        engines: list[Literal["frontend", "backend"]] = []
        combined_warnings: list[str] = []
        has_fe = any(
            tc.execution_scope in ("frontend", "combined")
            or any(st.scope == "frontend" for st in tc.steps)
            for tc in unified_cases
        )
        has_be = any(
            tc.execution_scope in ("backend", "combined")
            or any(st.scope == "backend" for st in tc.steps)
            for tc in unified_cases
        )
        if has_fe:
            engines.append("frontend")
        if has_be:
            engines.append("backend")
        for tc in unified_cases:
            step_scopes = {st.scope for st in tc.steps}
            if tc.execution_scope == "combined" or ("frontend" in step_scopes and "backend" in step_scopes):
                combined_warnings.append(
                    f"Scenario '{tc.test_case_id}' spans both frontend and backend steps; requires coordinated multi-engine execution."
                )

        # Deduplicate RAG attribution
        seen_chunks: set[Any] = set()
        unique_attr: list[dict[str, Any]] = []
        for attr in rag_attributions:
            key = (attr.get("document_id"), attr.get("chunk_id"))
            if key not in seen_chunks:
                seen_chunks.add(key)
                unique_attr.append(attr)

        avg_conf = round(sum(rag_confidences) / len(rag_confidences), 4) if rag_confidences else None
        total_ms = max(0, int((time.monotonic() - t0) * 1000))

        plan = UnifiedTestPlan(
            plan_id=f"plan-{req.project_id}-{uuid.uuid4().hex[:8]}",
            project_id=req.project_id,
            target_url=redact_url(validated_url),
            approval_required=True,
            execution_engines_required=engines,
            combined_workflow_warnings=combined_warnings,
            test_cases=unified_cases,
            capability_items=plan_items,
            module_counts=dict(Counter(tc.module for tc in unified_cases)),
            feature_counts=dict(Counter(tc.feature for tc in unified_cases)),
            category_counts=dict(Counter(tc.test_type for tc in unified_cases)),
        )

        return CapabilityOrchestrationResult(
            plan=plan,
            selected_capabilities=selected,
            selection_reasons=selection_reasons,
            skipped_capabilities=skipped_capabilities,
            discovery_summaries=discovery_summaries,
            duplicate_warnings=duplicate_warnings,
            assumptions=all_assumptions,
            manual_confirmations_required=manual_confirmations,
            validation_failures=validation_failures,
            capability_errors=capability_errors,
            rag_used=rag_used_any,
            rag_retrieval_method=rag_methods[0] if rag_methods else None,
            rag_attribution=unique_attr,
            rag_confidence=avg_conf,
            generation_latency_ms=total_ms,
            token_usage=None,
            approval_required=True,
        )
