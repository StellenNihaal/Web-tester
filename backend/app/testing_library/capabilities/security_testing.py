from types import SimpleNamespace
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.automation.api_executor import ApiExecutor
from app.automation.browser_engine import BrowserConfig, BrowserContextManager, BrowserManager, PageManager
from app.automation.frontend_executor import FrontendExecutor
from app.automation.playwright_services import NavigationService
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import EvidenceArtifact
from app.models.test_case import TestCase
from app.security.execution_policy import (
    ExecutionPolicyError,
    enforce_test_execution_policy,
    enforce_verified_target,
)
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.services.test_validator import _scan_for_code_injection
from app.services.website_analyzer import analyze_page
from app.testing_library.contracts import (
    CapabilityBugClassification,
    CapabilityDiscoveryInput,
    CapabilityDiscoveryResult,
    CapabilityExecutionInput,
    CapabilityExecutionResult,
    CapabilityExecutionState,
    CapabilityFunctionalOutcome,
    CapabilityGenerationInput,
    CapabilityGenerationResult,
    CapabilityMetadata,
    CapabilityValidationResult,
)
from app.testing_library.functional_scenario_generator import (
    FunctionalDiscoveryContext,
    FunctionalScenarioGenerator,
    _audit_serialized_case_for_secrets,
    _extract_discovered_selectors_by_route,
)
from app.testing_library.registry import CapabilityRegistry
from app.testing_library.scenario_model import FunctionalTestCase

SECURITY_TESTING_METADATA = CapabilityMetadata(
    capability_id="security_testing",
    display_name="Security Testing",
    description=(
        "Inspects discovered routes, forms, API endpoints, headers, cookies, and roles; "
        "generates grounded non-destructive OWASP-aligned FunctionalTestSuite scenarios; and "
        "executes authorized checks through FrontendExecutor and ApiExecutor."
    ),
    version="1.0.0",
    module_type="combined",
    rag_scope="both",
    requires_approval=True,
    supports_destructive=False,
    supports_background_job=True,
    tags=["security", "owasp", "auth", "rbac", "headers", "cors", "csrf", "session", "rate_limit"],
)

_MAX_SAFE_RATE_LIMIT_PROBES = 5
_AGGRESSIVE_KEYWORDS = (
    "dos attack",
    "denial of service",
    "flood",
    "brute force",
    "bruteforce",
    "credential stuffing",
    "mass fuzz",
    "sqlmap",
)


class SecurityFinding(BaseModel):
    """Structured security finding distinguishing confirmed bugs, suspicions, observations, and infra errors."""

    finding_id: str = Field(..., min_length=1, max_length=64)
    classification: Literal[
        "confirmed_vulnerability",
        "suspected_weakness",
        "configuration_observation",
        "infrastructure_error",
    ]
    category: Literal[
        "authentication",
        "access_control",
        "session_security",
        "security_headers",
        "cors",
        "csrf",
        "input_validation",
        "file_upload",
        "information_exposure",
        "rate_limiting",
        "other",
    ] = "other"
    affected_target: str = Field(..., min_length=1, max_length=512)
    severity: Literal["critical", "high", "medium", "low", "info"] = "medium"
    confidence: float = Field(..., ge=0.0, le=1.0)
    supporting_evidence: list[dict[str, Any]] = Field(default_factory=list)
    expected_secure_behavior: str = Field(..., min_length=3)
    observed_behavior: str = Field(..., min_length=3)
    reproduction_steps: list[str] = Field(default_factory=list)
    remediation_guidance: str = Field(..., min_length=3)


def _page_to_dict(p: Any) -> dict[str, Any]:
    url = str(getattr(p, "url", "") or (p.get("url") if isinstance(p, dict) else "") or "")
    route_path = getattr(p, "route_path", None) or (p.get("route_path") if isinstance(p, dict) else None)
    if not route_path and url:
        route_path = urlparse(url).path or "/"
    ie = getattr(p, "interactive_elements", None)
    if ie is None and isinstance(p, dict):
        ie = p.get("interactive_elements")
    return {
        "id": getattr(p, "id", None) if not isinstance(p, dict) else p.get("id"),
        "route_path": str(route_path or "/"),
        "url": redact_url(url) if url else "",
        "title": getattr(p, "title", None) if not isinstance(p, dict) else p.get("title"),
        "http_status": getattr(p, "http_status", None) if not isinstance(p, dict) else p.get("http_status"),
        "requires_auth": bool(
            getattr(p, "requires_auth", False) if not isinstance(p, dict) else p.get("requires_auth", False)
        ),
        "interactive_elements": redact_sensitive_data(ie or {}),
    }


def _endpoint_to_dict(ep: Any) -> dict[str, Any]:
    return {
        "method": str(getattr(ep, "method", None) or (ep.get("method") if isinstance(ep, dict) else "GET")).upper(),
        "path": str(getattr(ep, "path", None) or (ep.get("path") if isinstance(ep, dict) else "/")),
        "summary": getattr(ep, "summary", None) or (ep.get("summary") if isinstance(ep, dict) else None),
        "auth_required": bool(
            getattr(ep, "auth_required", False) if not isinstance(ep, dict) else ep.get("auth_required", False)
        ),
        "is_destructive": bool(
            getattr(ep, "is_destructive", False) if not isinstance(ep, dict) else ep.get("is_destructive", False)
        ),
        "request_schema": redact_sensitive_data(
            getattr(ep, "request_schema", None) if not isinstance(ep, dict) else ep.get("request_schema")
        ),
        "response_schema": redact_sensitive_data(
            getattr(ep, "response_schema", None) if not isinstance(ep, dict) else ep.get("response_schema")
        ),
    }


def _extract_security_observations(
    pages: list[dict[str, Any]],
    endpoints: list[dict[str, Any]],
    options: dict[str, Any],
) -> dict[str, Any]:
    auth_routes = [str(p.get("route_path") or "/") for p in pages if p.get("requires_auth")]
    auth_endpoints = [
        f"{ep['method']} {ep['path']}" for ep in endpoints if ep.get("auth_required")
    ]
    csrf_controls: list[str] = []
    file_upload_controls: list[str] = []
    form_input_count = 0

    for p in pages:
        ie = p.get("interactive_elements") if isinstance(p.get("interactive_elements"), dict) else {}
        for form in ie.get("forms") or []:
            if not isinstance(form, dict):
                continue
            for inp in form.get("inputs") or []:
                if not isinstance(inp, dict):
                    continue
                form_input_count += 1
                name_low = f"{inp.get('name', '')} {inp.get('id', '')}".lower()
                itype = str(inp.get("type") or inp.get("field_type") or "").lower()
                sel = str(inp.get("selector") or (f"#{inp['id']}" if inp.get("id") else inp.get("name") or ""))
                if any(k in name_low for k in ("csrf", "xsrf", "_token")):
                    csrf_controls.append(sel)
                if itype == "file":
                    file_upload_controls.append(sel)

    raw_headers = options.get("response_headers")
    raw_cookies = options.get("cookies")
    raw_cors = options.get("cors_headers")
    roles = list(options.get("roles") or [])

    uninspected: list[str] = []
    if not isinstance(raw_headers, dict):
        uninspected.append("response_headers_not_captured")
    if not isinstance(raw_cookies, list):
        uninspected.append("cookies_not_captured")
    if not isinstance(raw_cors, dict):
        uninspected.append("cors_headers_not_captured")

    # Summarize cookies safely without raw cookie values
    cookie_flags = []
    if isinstance(raw_cookies, list):
        for c in raw_cookies:
            if isinstance(c, dict):
                cookie_flags.append(
                    {
                        "name": str(c.get("name") or "cookie"),
                        "http_only": bool(c.get("httpOnly", c.get("http_only", False))),
                        "secure": bool(c.get("secure", False)),
                        "same_site": c.get("sameSite", c.get("same_site")),
                    }
                )

    return {
        "auth_protected_routes": sorted(set(auth_routes)),
        "auth_required_endpoints": sorted(set(auth_endpoints)),
        "roles_discovered": roles,
        "csrf_controls": sorted(set(csrf_controls)),
        "has_file_upload": len(file_upload_controls) > 0,
        "file_upload_controls": sorted(set(file_upload_controls)),
        "form_input_count": form_input_count,
        "response_headers_observed": isinstance(raw_headers, dict),
        "response_header_names": sorted(str(k) for k in raw_headers.keys()) if isinstance(raw_headers, dict) else [],
        "cookies_observed": isinstance(raw_cookies, list),
        "cookie_flags": cookie_flags,
        "cors_observed": isinstance(raw_cors, dict),
        "cors_headers": redact_sensitive_data(raw_cors) if isinstance(raw_cors, dict) else {},
        "uninspected_areas": uninspected,
    }


def _classify_category_from_case(tc: FunctionalTestCase) -> str:
    blob = f"{tc.feature} {tc.title} {tc.description}".lower()
    if any(k in blob for k in ("header", "csp", "hsts", "x-frame")):
        return "security_headers"
    if "cors" in blob:
        return "cors"
    if "csrf" in blob:
        return "csrf"
    if any(k in blob for k in ("session", "cookie", "httponly", "samesite")):
        return "session_security"
    if any(k in blob for k in ("role", "rbac", "horizontal", "vertical", "privilege", "access control")):
        return "access_control"
    if any(k in blob for k in ("upload", "file")):
        return "file_upload"
    if any(k in blob for k in ("rate limit", "rate-limit", "429", "throttl")):
        return "rate_limiting"
    if any(k in blob for k in ("leak", "exposure", "stack trace", "sensitive")):
        return "information_exposure"
    if any(k in blob for k in ("auth", "login", "401", "403", "unauthenticated")):
        return "authentication"
    if any(k in blob for k in ("input", "validation", "sanitiz")):
        return "input_validation"
    return "other"


class SecurityTestingCapability:
    """TestingCapability adapter for authorized, non-destructive security testing."""

    def __init__(
        self,
        *,
        db: Session | None = None,
        llm_client: Any | None = None,
        rag_retriever: Any | None = None,
        analyze_fn: Callable[..., Any] | None = None,
        scenario_generator_factory: Callable[..., FunctionalScenarioGenerator] | None = None,
        frontend_executor_factory: Callable[[Session], FrontendExecutor] | None = None,
        api_executor_factory: Callable[[Session], ApiExecutor] | None = None,
        browser_manager: BrowserManager | None = None,
    ) -> None:
        self.db = db
        self.llm_client = llm_client
        self.rag_retriever = rag_retriever
        self._analyze_fn = analyze_fn or analyze_page
        self._scenario_generator_factory = scenario_generator_factory
        self._frontend_executor_factory = frontend_executor_factory
        self._api_executor_factory = api_executor_factory
        self._browser_manager = browser_manager

    @property
    def metadata(self) -> CapabilityMetadata:
        return SECURITY_TESTING_METADATA

    def _resolve_project(self, project_id: int, options: dict[str, Any]) -> Project | None:
        proj = options.get("project")
        if proj is not None:
            return proj
        if self.db is not None:
            return self.db.query(Project).filter(Project.id == project_id).first()
        return None

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult:
        """Discover security-relevant surface observations without declaring unverified vulnerabilities."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        allow_local = bool(ctx.options.get("allow_local", False))
        allowed_domains = getattr(project, "allowed_domains", None) if project is not None else None
        validated_url = validate_target_url(
            ctx.target_url, allowed_domains=allowed_domains, allow_local=allow_local
        )

        pages_raw: list[Any] = list(ctx.options.get("pages") or [])
        endpoints_raw: list[Any] = list(ctx.options.get("endpoints") or [])

        if not pages_raw and ctx.options.get("use_existing") and self.db is not None:
            pages_raw = (
                self.db.query(DiscoveredPage)
                .filter(DiscoveredPage.project_id == ctx.project_id)
                .order_by(DiscoveredPage.id.asc())
                .all()
            )
        elif not pages_raw and ctx.options.get("page") is not None:
            pages_raw = [
                self._analyze_fn(
                    ctx.options["page"],
                    ctx.options.get("http_status", 200),
                    max_scrolls=int(ctx.options.get("max_scrolls", 1)),
                )
            ]
        elif not pages_raw and not endpoints_raw:
            owns_bm = self._browser_manager is None
            bm = self._browser_manager or BrowserManager(browser_type="chromium", headless=True)
            if owns_bm:
                bm.start()
            ctx_mgr = BrowserContextManager(bm)
            context = None
            page = None
            try:
                context = ctx_mgr.create_context(BrowserConfig(record_video=False, record_trace=False))
                page = PageManager.create_page(context, timeout_ms=ctx.timeout_ms)
                nav = NavigationService(timeout_ms=ctx.timeout_ms)
                nav_res = nav.navigate(
                    page,
                    validated_url,
                    allowed_domains=allowed_domains,
                    allow_local=allow_local,
                )
                pages_raw = [
                    self._analyze_fn(
                        page,
                        getattr(nav_res, "http_status", 200),
                        max_scrolls=int(ctx.options.get("max_scrolls", 1)),
                    )
                ]
            finally:
                PageManager.close_page(page)
                ctx_mgr.close_context(context)
                if owns_bm:
                    bm.stop()

        if not endpoints_raw and ctx.options.get("use_existing") and self.db is not None:
            endpoints_raw = (
                self.db.query(DiscoveredEndpoint)
                .filter(DiscoveredEndpoint.project_id == ctx.project_id)
                .order_by(DiscoveredEndpoint.id.asc())
                .all()
            )

        page_dicts = [_page_to_dict(p) for p in pages_raw]
        endpoint_dicts = [_endpoint_to_dict(ep) for ep in endpoints_raw]
        sec_obs = _extract_security_observations(page_dicts, endpoint_dicts, ctx.options)

        warnings: list[str] = []
        if sec_obs["uninspected_areas"]:
            warnings.append(
                f"Uninspected security configuration areas (not classified as vulnerabilities): {sec_obs['uninspected_areas']}."
            )

        return CapabilityDiscoveryResult(
            capability_id=SECURITY_TESTING_METADATA.capability_id,
            project_id=ctx.project_id,
            target_url=redact_url(validated_url),
            discovered_artifacts={
                "pages": page_dicts,
                "endpoints": endpoint_dicts,
                "security_observations": sec_obs,
            },
            warnings=warnings,
            metadata={
                "page_count": len(page_dicts),
                "endpoint_count": len(endpoint_dicts),
                "has_file_upload": sec_obs["has_file_upload"],
            },
        )

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult:
        """Generate grounded, non-destructive OWASP-aligned security scenarios via FunctionalScenarioGenerator."""
        pages = ctx.discovery_result.discovered_artifacts.get("pages") or []
        endpoints = ctx.discovery_result.discovered_artifacts.get("endpoints") or []
        sec_obs = ctx.discovery_result.discovered_artifacts.get("security_observations") or {}
        if not pages and not endpoints:
            raise ValueError("Cannot generate security scenarios without discovered pages or API endpoints.")

        project = self._resolve_project(ctx.project_id, ctx.options)
        disc_ctx = FunctionalDiscoveryContext.from_discovery_records(
            project=project,
            pages=pages,
            endpoints=endpoints,
            roles=sec_obs.get("roles_discovered") or ctx.options.get("roles") or [],
            configurations={
                "response_headers_observed": bool(sec_obs.get("response_headers_observed")),
                "cookies_observed": bool(sec_obs.get("cookies_observed")),
                "cors_observed": bool(sec_obs.get("cors_observed")),
                "has_file_upload": bool(sec_obs.get("has_file_upload")),
                "csrf_controls": sec_obs.get("csrf_controls") or [],
            },
            capability_refs=[SECURITY_TESTING_METADATA.capability_id],
            business_rules=ctx.options.get("business_rules") or [],
        )

        focus = ctx.focus or (
            "Non-destructive OWASP security verification: authentication enforcement, "
            "access control boundaries, session/cookie flags, security headers, CORS, "
            "CSRF indicators, safe input validation, and bounded rate-limit checks"
        )

        if self._scenario_generator_factory is not None:
            gen = self._scenario_generator_factory()
        else:
            gen = FunctionalScenarioGenerator(
                db=self.db,
                llm_client=self.llm_client,
                rag_retriever=self.rag_retriever,
                rag_enabled=ctx.rag_enabled,
            )

        gen_res = gen.generate(
            disc_ctx,
            suite_id=f"suite-security-{ctx.project_id}",
            suite_name="Non-Destructive Security Functional Suite",
            max_cases=min(ctx.max_cases, 20),
            focus=focus,
            use_ai=ctx.use_ai,
        )

        val_res = self.validate(
            [tc.model_dump(mode="json") for tc in gen_res.suite.test_cases],
            ctx.discovery_result,
        )
        warnings = list(gen_res.warnings) + list(val_res.errors)

        return CapabilityGenerationResult(
            capability_id=SECURITY_TESTING_METADATA.capability_id,
            project_id=ctx.project_id,
            scenarios=val_res.valid_scenarios,
            ai_assisted=gen_res.ai_assisted,
            rag_used=gen_res.rag_used,
            rag_retrieval_method=gen_res.rag_retrieval_method,
            rag_attribution=list(gen_res.rag_attribution),
            rag_confidence=gen_res.rag_confidence,
            assumptions=list(gen_res.assumptions),
            warnings=warnings,
        )

    def validate(
        self,
        scenarios: list[dict[str, Any]],
        discovery_result: CapabilityDiscoveryResult,
    ) -> CapabilityValidationResult:
        """Validate schemas, secrets, grounding, and non-destructive security safety limits."""
        pages = discovery_result.discovered_artifacts.get("pages") or []
        endpoints = discovery_result.discovered_artifacts.get("endpoints") or []
        sec_obs = discovery_result.discovered_artifacts.get("security_observations") or {}
        if not pages and not endpoints:
            return CapabilityValidationResult(
                capability_id=SECURITY_TESTING_METADATA.capability_id,
                is_valid=False,
                rejected_scenarios=redact_sensitive_data(list(scenarios)),
                errors=["Discovery result contains no pages or endpoints for security validation."],
            )

        disc_ctx = FunctionalDiscoveryContext.from_discovery_records(pages=pages, endpoints=endpoints)
        allowed_routes, selectors_by_route = _extract_discovered_selectors_by_route(disc_ctx)
        all_selectors: set[str] = set()
        for s in selectors_by_route.values():
            all_selectors.update(s)
        allowed_endpoints = {(ep["method"], ep["path"]) for ep in disc_ctx.endpoints}

        valid_scenarios: list[dict[str, Any]] = []
        rejected_scenarios: list[dict[str, Any]] = []
        errors: list[str] = []

        for raw in scenarios:
            try:
                _scan_for_code_injection(raw)
                tc = FunctionalTestCase.model_validate(raw)
                _audit_serialized_case_for_secrets(tc)
            except Exception as exc:
                rejected_scenarios.append(redact_sensitive_data(raw))
                errors.append(str(redact_sensitive_data(str(exc))))
                continue

            blob = f"{tc.feature} {tc.title} {tc.description}".lower()
            if any(k in blob for k in _AGGRESSIVE_KEYWORDS):
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(
                    f"Scenario '{tc.test_case_id}' rejected: aggressive brute-force/DoS/fuzzing patterns are prohibited."
                )
                continue

            if "upload" in blob and not sec_obs.get("has_file_upload"):
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(
                    f"Scenario '{tc.test_case_id}' references file upload which was not discovered."
                )
                continue

            if any(k in blob for k in ("rate limit", "rate-limit", "throttl")) and len(tc.steps) > _MAX_SAFE_RATE_LIMIT_PROBES:
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(
                    f"Scenario '{tc.test_case_id}' exceeds bounded rate-limit probe cap ({_MAX_SAFE_RATE_LIMIT_PROBES} steps)."
                )
                continue

            grounding_err: str | None = None
            for step in tc.steps:
                if step.scope == "frontend" and step.target:
                    tgt = step.target.strip()
                    if tgt.startswith("/") and allowed_routes and tgt not in allowed_routes:
                        grounding_err = f"Undiscovered route '{tgt}'"
                        break
                    if (
                        step.action.lower() in {"fill", "type", "click", "check", "uncheck"}
                        and not tgt.startswith("/")
                        and all_selectors
                        and tgt not in all_selectors
                    ):
                        grounding_err = f"Undiscovered selector '{tgt}'"
                        break
                elif step.scope == "backend" and step.target:
                    method = (step.endpoint_method or "GET").upper()
                    path = step.target.strip()
                    if allowed_endpoints and (method, path) not in allowed_endpoints:
                        grounding_err = f"Undiscovered API endpoint '{method} {path}'"
                        break
            if grounding_err is not None:
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(f"Scenario '{tc.test_case_id}': {grounding_err}.")
                continue

            valid_scenarios.append(tc.model_dump(mode="json"))

        meta = discovery_result.metadata or {}
        project = meta.get("project")
        if project is not None and valid_scenarios:
            from app.database.base import utc_now

            tc_proxies = [
                SimpleNamespace(
                    id=idx + 1,
                    project_id=discovery_result.project_id,
                    approval_status=meta.get("approval_status", "pending"),
                    approved_at=utc_now() if meta.get("approval_status") == "approved" else None,
                    is_destructive=bool(s.get("is_destructive", False)),
                )
                for idx, s in enumerate(valid_scenarios)
            ]
            try:
                enforce_verified_target(
                    project,
                    target_url=discovery_result.target_url,
                    require_verified_target=bool(meta.get("require_verified_target", False)),
                    db=self.db,
                    expected_project_id=discovery_result.project_id,
                )
                enforce_test_execution_policy(
                    project,
                    tc_proxies,
                    confirm_destructive=bool(meta.get("confirm_destructive", False)),
                )
            except Exception as exc:
                errors.append(str(redact_sensitive_data(str(exc))))
                return CapabilityValidationResult(
                    capability_id=SECURITY_TESTING_METADATA.capability_id,
                    is_valid=False,
                    valid_scenarios=[],
                    rejected_scenarios=redact_sensitive_data(valid_scenarios) + rejected_scenarios,
                    errors=errors,
                )

        return CapabilityValidationResult(
            capability_id=SECURITY_TESTING_METADATA.capability_id,
            is_valid=len(errors) == 0 and len(valid_scenarios) > 0,
            valid_scenarios=valid_scenarios,
            rejected_scenarios=rejected_scenarios,
            errors=errors,
        )

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult:
        """Execute an approved, non-destructive security scenario via FrontendExecutor or ApiExecutor."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise ValueError(f"Project {ctx.project_id} is required for security execution.")

        validate_target_url(
            ctx.target_url,
            allowed_domains=getattr(project, "allowed_domains", None),
            allow_local=ctx.allow_local,
        )
        enforce_verified_target(
            project,
            target_url=ctx.target_url,
            require_verified_target=bool(
                ctx.options.get("require_verified_target")
                or getattr(project, "environment_type", "") == "production"
            ),
            db=self.db,
            expected_project_id=ctx.project_id,
        )

        tc_model = FunctionalTestCase.model_validate(ctx.scenario)
        _audit_serialized_case_for_secrets(tc_model)

        is_backend = tc_model.execution_scope == "backend"
        module_type = "backend" if is_backend else "frontend"

        test_case = ctx.options.get("test_case")
        if test_case is None:
            sdef = tc_model.to_structured_definition()
            if is_backend:
                first_be = next((s for s in tc_model.steps if s.scope == "backend"), tc_model.steps[0])
                sdef["request"] = {
                    "method": first_be.endpoint_method or "GET",
                    "path": first_be.target or "/",
                }
                sdef["assertions"] = {
                    "expected_status_codes": tc_model.expected_results[0].expected_status_codes or [200, 401, 403]
                }
            else:
                sdef["start_url"] = ctx.target_url
            test_case = TestCase(
                project_id=ctx.project_id,
                module_type=module_type,
                title=f"[{tc_model.test_case_id}] {tc_model.title}"[:255],
                description=tc_model.description,
                category="security",
                severity=tc_model.severity,
                target_identifier=ctx.target_url[:512],
                is_destructive=tc_model.is_destructive,
                structured_definition=sdef,
                expected_result=tc_model.expected_results[0].summary,
                approval_status=str(ctx.options.get("approval_status") or "pending"),
            )

        enforce_test_execution_policy(
            project,
            [test_case],
            confirm_destructive=ctx.confirm_destructive,
        )

        auth_profile = ctx.options.get("auth_profile")
        if auth_profile is None and ctx.auth_profile_id is not None and self.db is not None:
            auth_profile = (
                self.db.query(AuthProfile)
                .filter(
                    AuthProfile.id == ctx.auth_profile_id,
                    AuthProfile.project_id == ctx.project_id,
                )
                .first()
            )

        test_run = ctx.options.get("test_run")
        if test_run is None:
            user_id = int(ctx.options.get("user_id") or getattr(project, "owner_id", 1))
            test_run = TestRun(
                project_id=ctx.project_id,
                module_type=module_type,
                auth_profile_id=ctx.auth_profile_id,
                browser=ctx.browser if not is_backend else None,
                viewport_width=ctx.viewport_width if not is_backend else None,
                viewport_height=ctx.viewport_height if not is_backend else None,
                status="queued",
                total_tests=1,
                created_by=user_id,
            )
            if self.db is not None:
                self.db.add(test_run)
                self.db.commit()
                self.db.refresh(test_run)

        defer_finalization = (
            bool(ctx.options.get("defer_run_finalization", False))
            and ctx.options.get("test_run") is not None
        )
        if is_backend:
            if self.db is None and self._api_executor_factory is None:
                raise ValueError("Database session 'db' or api_executor_factory is required.")
            api_exec = (
                self._api_executor_factory(self.db)  # type: ignore[arg-type]
                if self._api_executor_factory is not None
                else ApiExecutor(self.db)  # type: ignore[arg-type]
            )
            exec_kwargs: dict[str, Any] = {
                "auth_profile": auth_profile,
                "confirm_destructive": ctx.confirm_destructive,
                "allow_local": ctx.allow_local,
            }
            if defer_finalization:
                exec_kwargs["finalize_run"] = False
            completed_run = api_exec.execute_run(
                test_run,
                project,
                [test_case],
                **exec_kwargs,
            )
        else:
            if self.db is None and self._frontend_executor_factory is None:
                raise ValueError("Database session 'db' or frontend_executor_factory is required.")
            fe_exec = (
                self._frontend_executor_factory(self.db)  # type: ignore[arg-type]
                if self._frontend_executor_factory is not None
                else FrontendExecutor(self.db)  # type: ignore[arg-type]
            )
            exec_kwargs = {
                "auth_profile": auth_profile,
                "confirm_destructive": ctx.confirm_destructive,
                "allow_local": ctx.allow_local,
                "browser_config": ctx.options.get("browser_config"),
            }
            if defer_finalization:
                exec_kwargs["finalize_run"] = False
            completed_run = fe_exec.execute_run(
                test_run,
                project,
                [test_case],
                **exec_kwargs,
            )

        result_row: TestResult | None = ctx.options.get("test_result")
        if result_row is None and getattr(completed_run, "results", None):
            tc_db_id = getattr(test_case, "id", None)
            if tc_db_id is not None:
                for candidate in reversed(completed_run.results):
                    if getattr(candidate, "test_case_id", None) == tc_db_id:
                        result_row = candidate
                        break
            last = completed_run.results[-1]
            # In a shared run, the last row may belong to a different TestCase.
            if result_row is None and None in (tc_db_id, getattr(last, "test_case_id", None)):
                result_row = last
        elif result_row is None and self.db is not None and getattr(completed_run, "id", None):
            q = self.db.query(TestResult).filter(TestResult.test_run_id == completed_run.id)
            if getattr(test_case, "id", None) is not None:
                q = q.filter(TestResult.test_case_id == test_case.id)
            result_row = q.order_by(TestResult.id.desc()).first()

        evidence_refs: list[dict[str, Any]] = []
        if result_row is not None and getattr(result_row, "artifacts", None):
            for art in result_row.artifacts:
                evidence_refs.append(
                    {"artifact_type": getattr(art, "artifact_type", None), "file_path": getattr(art, "file_path", None)}
                )
        elif result_row is not None and self.db is not None and getattr(result_row, "id", None):
            for art in self.db.query(EvidenceArtifact).filter(EvidenceArtifact.test_result_id == result_row.id).all():
                evidence_refs.append({"artifact_type": art.artifact_type, "file_path": art.file_path})

        raw_status = getattr(result_row, "status", None) or (
            "passed" if getattr(completed_run, "passed_tests", 0) > 0 else "error"
        )
        exec_state: CapabilityExecutionState = "EXECUTION_ERROR" if raw_status == "error" else "COMPLETED"
        func_outcome: CapabilityFunctionalOutcome = (
            "PASSED" if raw_status == "passed" else ("INCONCLUSIVE" if raw_status == "error" else "FAILED")
        )
        bug_cls: Optional[CapabilityBugClassification] = (
            None
            if func_outcome == "PASSED"
            else ("INFRASTRUCTURE_ERROR" if exec_state == "EXECUTION_ERROR" else "POTENTIAL_BUG")
        )

        findings: list[dict[str, Any]] = []
        if func_outcome != "PASSED":
            has_evidence = bool(evidence_refs or getattr(result_row, "api_response_received", None))
            finding_cls: Literal[
                "confirmed_vulnerability",
                "suspected_weakness",
                "configuration_observation",
                "infrastructure_error",
            ]
            if exec_state == "EXECUTION_ERROR":
                finding_cls = "infrastructure_error"
                conf = 0.2
            elif has_evidence:
                finding_cls = "suspected_weakness"
                conf = 0.75
            else:
                finding_cls = "configuration_observation"
                conf = 0.45

            findings.append(
                SecurityFinding(
                    finding_id=f"SEC-{tc_model.test_case_id}",
                    classification=finding_cls,
                    category=_classify_category_from_case(tc_model),  # type: ignore[arg-type]
                    affected_target=redact_url(ctx.target_url),
                    severity=tc_model.severity,
                    confidence=conf,
                    supporting_evidence=redact_sensitive_data(evidence_refs),
                    expected_secure_behavior=tc_model.expected_results[0].summary,
                    observed_behavior=str(
                        redact_sensitive_data(getattr(result_row, "error_description", None) or raw_status)
                    ),
                    reproduction_steps=[s.description for s in tc_model.steps],
                    remediation_guidance="Review access control, header, session, or validation policy for the affected target.",
                ).model_dump(mode="json")
            )

        return CapabilityExecutionResult(
            capability_id=SECURITY_TESTING_METADATA.capability_id,
            scenario_id=tc_model.test_case_id,
            execution_state=exec_state,
            functional_outcome=func_outcome,
            bug_classification=bug_cls,
            expected_outcome=tc_model.expected_results[0].summary,
            actual_outcome=redact_sensitive_data(getattr(result_row, "error_description", None) or raw_status),
            duration_ms=int(getattr(result_row, "duration_ms", 0) or 0),
            final_url=redact_url(ctx.target_url),
            error_message=redact_sensitive_data(getattr(result_row, "error_description", None)),
            evidence_refs=redact_sensitive_data(evidence_refs),
            details=redact_sensitive_data(
                {
                    "test_run_id": getattr(completed_run, "id", None),
                    "test_result_id": getattr(result_row, "id", None),
                    "execution_scope": tc_model.execution_scope,
                    "findings": findings,
                }
            ),
        )

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]:
        """Summarize security capability execution results and findings."""
        all_findings: list[dict[str, Any]] = []
        for r in results:
            all_findings.extend((r.details or {}).get("findings") or [])
        return {
            "capability_id": SECURITY_TESTING_METADATA.capability_id,
            "total_checks": len(results),
            "passed": sum(1 for r in results if r.functional_outcome == "PASSED"),
            "failed": sum(1 for r in results if r.functional_outcome == "FAILED"),
            "execution_errors": sum(1 for r in results if r.execution_state == "EXECUTION_ERROR"),
            "finding_count": len(all_findings),
            "findings": redact_sensitive_data(all_findings),
            "results": [r.to_redacted_summary() for r in results],
        }


def register_security_testing_capability(
    registry: CapabilityRegistry,
    **kwargs: Any,
) -> CapabilityMetadata:
    """Explicitly instantiate and register SecurityTestingCapability in the supplied registry."""
    capability = SecurityTestingCapability(**kwargs)
    return registry.register(capability)
