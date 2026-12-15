from types import SimpleNamespace
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.automation.browser_engine import BrowserConfig, BrowserContextManager, BrowserManager, PageManager
from app.automation.frontend_executor import FrontendExecutor
from app.automation.playwright_services import NavigationService
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredPage
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import EvidenceArtifact
from app.models.test_case import TestCase
from app.schemas.auto_signup import VerifiedDeliveryConfig
from app.security.execution_policy import (
    ExecutionPolicyError,
    enforce_test_execution_policy,
    enforce_verified_target,
)
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.services.auto_signup_batch_service import _is_non_routable_email_sink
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

LOGIN_TESTING_METADATA = CapabilityMetadata(
    capability_id="login_testing",
    display_name="Login & Authentication Testing",
    description=(
        "Discovers login forms, session/logout controls, password recovery, OTP/MFA steps, "
        "and protected routes; generates grounded FunctionalTestSuite scenarios via "
        "FunctionalScenarioGenerator + RAG; and executes approved flows through FrontendExecutor."
    ),
    version="1.0.0",
    module_type="frontend",
    rag_scope="frontend",
    requires_approval=True,
    supports_destructive=True,
    supports_background_job=True,
    tags=["login", "authentication", "session", "logout", "mfa", "otp", "password_reset"],
)

_MAX_SAFE_LOGIN_ATTEMPTS = 5


def _page_to_dict(p: Any) -> dict[str, Any]:
    url = str(getattr(p, "url", "") or (p.get("url") if isinstance(p, dict) else "") or "")
    route_path = getattr(p, "route_path", None) or (p.get("route_path") if isinstance(p, dict) else None)
    if not route_path and url:
        route_path = urlparse(url).path or "/"
    ie = getattr(p, "interactive_elements", None)
    if ie is None and isinstance(p, dict):
        ie = p.get("interactive_elements")
    nav_links = getattr(p, "navigation_links", None)
    if nav_links is None and isinstance(p, dict):
        nav_links = p.get("navigation_links")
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
        "navigation_links": list(nav_links or []),
    }


def _extract_auth_observations(pages: list[dict[str, Any]]) -> dict[str, Any]:
    login_forms: list[dict[str, Any]] = []
    remember_me_controls: list[str] = []
    logout_controls: list[str] = []
    recovery_links: list[str] = []
    otp_mfa_controls: list[str] = []
    protected_routes: list[str] = []
    all_selectors: set[str] = set()

    for p in pages:
        route = str(p.get("route_path") or "/")
        if p.get("requires_auth"):
            protected_routes.append(route)
        ie = p.get("interactive_elements") if isinstance(p.get("interactive_elements"), dict) else {}

        for form in ie.get("forms") or []:
            if not isinstance(form, dict):
                continue
            inputs = [i for i in (form.get("inputs") or []) if isinstance(i, dict)]
            has_pw = any(
                str(i.get("type") or "").lower() == "password"
                or "password" in str(i.get("name") or "").lower()
                for i in inputs
            )
            has_otp = any(
                any(k in f"{i.get('name', '')} {i.get('autocomplete', '')} {i.get('label', '')}".lower() for k in ("otp", "one-time-code", "mfa", "2fa", "verification"))
                for i in inputs
            )
            if form.get("selector"):
                all_selectors.add(str(form["selector"]))
            for inp in inputs:
                sel = inp.get("selector") or (f"#{inp['id']}" if inp.get("id") else None)
                if sel:
                    all_selectors.add(str(sel))
                if inp.get("name"):
                    all_selectors.add(f"[name='{inp['name']}']")
                    all_selectors.add(f'[name="{inp["name"]}"]')
                label_blob = f"{inp.get('name', '')} {inp.get('id', '')} {inp.get('label', '')}".lower()
                if str(inp.get("type") or "").lower() == "checkbox" and "remember" in label_blob and sel:
                    remember_me_controls.append(str(sel))
                if any(k in label_blob for k in ("otp", "mfa", "2fa", "one-time-code")) and sel:
                    otp_mfa_controls.append(str(sel))
            if has_pw:
                login_forms.append({"route_path": route, "selector": form.get("selector"), "inputs": inputs})
            if has_otp and not otp_mfa_controls and form.get("selector"):
                otp_mfa_controls.append(str(form["selector"]))

        for inp in ie.get("standalone_inputs") or []:
            if not isinstance(inp, dict):
                continue
            sel = inp.get("selector") or (f"#{inp['id']}" if inp.get("id") else None)
            if sel:
                all_selectors.add(str(sel))
            blob = f"{inp.get('name', '')} {inp.get('autocomplete', '')} {inp.get('label', '')}".lower()
            if any(k in blob for k in ("otp", "one-time-code", "mfa", "2fa")) and sel:
                otp_mfa_controls.append(str(sel))

        for btn in ie.get("buttons") or []:
            if not isinstance(btn, dict):
                continue
            sel = btn.get("selector") or (f"#{btn['id']}" if btn.get("id") else None)
            if sel:
                all_selectors.add(str(sel))
            txt = f"{btn.get('text', '')} {btn.get('aria_label', '')} {btn.get('id', '')}".lower()
            if any(k in txt for k in ("logout", "log out", "sign out", "signout")) and sel:
                logout_controls.append(str(sel))
            if any(k in txt for k in ("forgot", "reset password", "recover")) and sel:
                recovery_links.append(str(sel))

        for lnk in p.get("navigation_links") or []:
            href = lnk.get("href") if isinstance(lnk, dict) else str(lnk)
            text = lnk.get("text", "") if isinstance(lnk, dict) else str(lnk)
            blob = f"{href} {text}".lower()
            if any(k in blob for k in ("forgot", "reset-password", "reset_password", "recover")):
                recovery_links.append(str(href))
            if any(k in blob for k in ("logout", "signout", "sign-out")):
                logout_controls.append(str(href))

    return {
        "login_forms": login_forms,
        "has_login_form": len(login_forms) > 0,
        "has_remember_me": len(remember_me_controls) > 0,
        "remember_me_controls": sorted(set(remember_me_controls)),
        "has_logout": len(logout_controls) > 0,
        "logout_controls": sorted(set(logout_controls)),
        "has_password_recovery": len(recovery_links) > 0,
        "recovery_links": sorted(set(recovery_links)),
        "has_otp_mfa": len(otp_mfa_controls) > 0,
        "otp_mfa_controls": sorted(set(otp_mfa_controls)),
        "protected_routes": sorted(set(protected_routes)),
        "selectors": sorted(all_selectors),
    }


def _requires_external_notification_sink(tc: FunctionalTestCase) -> bool:
    blob = f"{tc.feature} {tc.title} {tc.description}".lower()
    return any(k in blob for k in ("otp", "mfa", "forgot", "password reset", "password-reset", "recovery"))


def _validate_safe_notification_config(
    tc: FunctionalTestCase,
    *,
    delivery_config: VerifiedDeliveryConfig | None,
) -> None:
    if not _requires_external_notification_sink(tc):
        return
    cfg = delivery_config or VerifiedDeliveryConfig(mode="non_delivery")
    if cfg.mode == "explicitly_authorized_delivery":
        if not cfg.allow_real_delivery or not (cfg.explicit_delivery_authorized_by or "").strip():
            raise ExecutionPolicyError(
                f"Scenario '{tc.test_case_id}' requires explicit authorization for real OTP/reset notifications."
            )
        return
    if cfg.mode == "verified_test_sink" and not cfg.sink_verified:
        raise ExecutionPolicyError(
            f"Scenario '{tc.test_case_id}' requires sink_verified=True for verified_test_sink mode."
        )
    verified_domains = {d.lower().strip(".") for d in cfg.verified_email_sink_domains if d and d.strip(".")}
    inputs = (tc.test_data.inputs if tc.test_data else {}) or {}
    for k, v in inputs.items():
        if isinstance(v, str) and "email" in k.lower() and "@" in v:
            if _is_non_routable_email_sink(v):
                continue
            dom = v.strip().lower().rsplit("@", 1)[-1].strip(".")
            if cfg.mode == "verified_test_sink" and dom in verified_domains:
                continue
            raise ExecutionPolicyError(
                f"Scenario '{tc.test_case_id}' targets unverified external email '{dom}' for OTP/password-reset flow."
            )


class LoginTestingCapability:
    """TestingCapability adapter for login, session, recovery, OTP/MFA, and protected-route testing."""

    def __init__(
        self,
        *,
        db: Session | None = None,
        llm_client: Any | None = None,
        rag_retriever: Any | None = None,
        analyze_fn: Callable[..., Any] | None = None,
        scenario_generator_factory: Callable[..., FunctionalScenarioGenerator] | None = None,
        executor_factory: Callable[[Session], FrontendExecutor] | None = None,
        browser_manager: BrowserManager | None = None,
    ) -> None:
        self.db = db
        self.llm_client = llm_client
        self.rag_retriever = rag_retriever
        self._analyze_fn = analyze_fn or analyze_page
        self._scenario_generator_factory = scenario_generator_factory
        self._executor_factory = executor_factory
        self._browser_manager = browser_manager

    @property
    def metadata(self) -> CapabilityMetadata:
        return LOGIN_TESTING_METADATA

    def _resolve_project(self, project_id: int, options: dict[str, Any]) -> Project | None:
        proj = options.get("project")
        if proj is not None:
            return proj
        if self.db is not None:
            return self.db.query(Project).filter(Project.id == project_id).first()
        return None

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult:
        """Discover actual login, session, recovery, OTP/MFA, and protected-route observations."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        allow_local = bool(ctx.options.get("allow_local", False))
        allowed_domains = getattr(project, "allowed_domains", None) if project is not None else None
        validated_url = validate_target_url(
            ctx.target_url, allowed_domains=allowed_domains, allow_local=allow_local
        )

        pages_raw: list[Any] = []
        warnings: list[str] = []

        if "pages" in ctx.options and isinstance(ctx.options["pages"], list):
            pages_raw = list(ctx.options["pages"])
        elif ctx.options.get("use_existing") and self.db is not None:
            pages_raw = (
                self.db.query(DiscoveredPage)
                .filter(DiscoveredPage.project_id == ctx.project_id)
                .order_by(DiscoveredPage.id.asc())
                .all()
            )
        elif ctx.options.get("page") is not None:
            pages_raw = [
                self._analyze_fn(
                    ctx.options["page"],
                    ctx.options.get("http_status", 200),
                    max_scrolls=int(ctx.options.get("max_scrolls", 1)),
                )
            ]
        else:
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

        page_dicts = [_page_to_dict(p) for p in pages_raw]
        auth_obs = _extract_auth_observations(page_dicts)
        if not auth_obs["has_login_form"] and not auth_obs["protected_routes"]:
            warnings.append("No login form or authentication controls discovered on target pages.")

        return CapabilityDiscoveryResult(
            capability_id=LOGIN_TESTING_METADATA.capability_id,
            project_id=ctx.project_id,
            target_url=redact_url(validated_url),
            discovered_artifacts={
                "pages": page_dicts,
                "auth_observations": auth_obs,
                "selectors": auth_obs["selectors"],
            },
            warnings=warnings,
            metadata={
                "has_login_form": auth_obs["has_login_form"],
                "has_otp_mfa": auth_obs["has_otp_mfa"],
                "has_password_recovery": auth_obs["has_password_recovery"],
            },
        )

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult:
        """Generate grounded FunctionalTestSuite login/auth scenarios via FunctionalScenarioGenerator."""
        pages = ctx.discovery_result.discovered_artifacts.get("pages") or []
        auth_obs = ctx.discovery_result.discovered_artifacts.get("auth_observations") or {}
        if not auth_obs.get("has_login_form") and not auth_obs.get("protected_routes"):
            raise ValueError(
                "Cannot generate login scenarios: no login form or protected routes were discovered."
            )

        project = self._resolve_project(ctx.project_id, ctx.options)
        disc_ctx = FunctionalDiscoveryContext.from_discovery_records(
            project=project,
            pages=pages,
            endpoints=ctx.options.get("endpoints") or [],
            roles=ctx.options.get("roles") or [],
            configurations={
                "has_remember_me": bool(auth_obs.get("has_remember_me")),
                "has_logout": bool(auth_obs.get("has_logout")),
                "has_password_recovery": bool(auth_obs.get("has_password_recovery")),
                "has_otp_mfa": bool(auth_obs.get("has_otp_mfa")),
            },
            capability_refs=[LOGIN_TESTING_METADATA.capability_id],
            business_rules=ctx.options.get("business_rules") or [],
        )

        observed_features = ["valid and invalid login", "empty and malformed credentials"]
        if auth_obs.get("has_remember_me"):
            observed_features.append("remember-me persistence")
        if auth_obs.get("has_logout"):
            observed_features.append("logout and session invalidation")
        if auth_obs.get("has_password_recovery"):
            observed_features.append("forgot-password and reset workflow")
        if auth_obs.get("has_otp_mfa"):
            observed_features.append("OTP/MFA verification and expiry")
        if auth_obs.get("protected_routes"):
            observed_features.append("protected-route unauthorized redirect")

        focus = ctx.focus or f"Authentication testing for observed features: {', '.join(observed_features)}"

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
            suite_id=f"suite-login-{ctx.project_id}",
            suite_name="Login & Authentication Functional Suite",
            max_cases=min(ctx.max_cases, 20),
            focus=focus,
            use_ai=ctx.use_ai,
        )

        # Reject any scenario that invents OTP/MFA or password-recovery when not discovered
        val_res = self.validate(
            [tc.model_dump(mode="json") for tc in gen_res.suite.test_cases],
            ctx.discovery_result,
        )
        warnings = list(gen_res.warnings) + list(val_res.errors)

        return CapabilityGenerationResult(
            capability_id=LOGIN_TESTING_METADATA.capability_id,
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
        """Validate FunctionalTestCase schemas, auth feature grounding, brute-force limits, and policies."""
        pages = discovery_result.discovered_artifacts.get("pages") or []
        auth_obs = discovery_result.discovered_artifacts.get("auth_observations") or {}
        if not pages:
            return CapabilityValidationResult(
                capability_id=LOGIN_TESTING_METADATA.capability_id,
                is_valid=False,
                rejected_scenarios=redact_sensitive_data(list(scenarios)),
                errors=["Discovery result contains no pages for login validation."],
            )

        disc_ctx = FunctionalDiscoveryContext.from_discovery_records(pages=pages)
        allowed_routes, selectors_by_route = _extract_discovered_selectors_by_route(disc_ctx)
        all_selectors: set[str] = set()
        for s in selectors_by_route.values():
            all_selectors.update(s)

        valid_scenarios: list[dict[str, Any]] = []
        rejected_scenarios: list[dict[str, Any]] = []
        errors: list[str] = []
        negative_login_count = 0

        meta = discovery_result.metadata or {}
        delivery_raw = meta.get("delivery_config")
        delivery_cfg = (
            delivery_raw
            if isinstance(delivery_raw, VerifiedDeliveryConfig)
            else (
                VerifiedDeliveryConfig.model_validate(delivery_raw)
                if delivery_raw is not None
                else None
            )
        )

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
            if any(k in blob for k in ("otp", "mfa", "2fa")) and not auth_obs.get("has_otp_mfa"):
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(f"Scenario '{tc.test_case_id}' references OTP/MFA which was not discovered.")
                continue
            if any(k in blob for k in ("forgot", "password reset", "password-reset")) and not auth_obs.get("has_password_recovery"):
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(f"Scenario '{tc.test_case_id}' references password recovery which was not discovered.")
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
            if grounding_err is not None:
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(f"Scenario '{tc.test_case_id}': {grounding_err}.")
                continue

            if tc.test_type == "negative":
                negative_login_count += 1
                if negative_login_count > _MAX_SAFE_LOGIN_ATTEMPTS and not meta.get("allow_extended_lockout_tests"):
                    rejected_scenarios.append(tc.to_redacted_dict())
                    errors.append(
                        f"Scenario '{tc.test_case_id}' exceeds safe negative-login attempt cap ({_MAX_SAFE_LOGIN_ATTEMPTS}) to prevent account lockouts."
                    )
                    continue

            try:
                _validate_safe_notification_config(tc, delivery_config=delivery_cfg)
            except ExecutionPolicyError as pol_exc:
                rejected_scenarios.append(tc.to_redacted_dict())
                errors.append(str(pol_exc))
                continue

            valid_scenarios.append(tc.model_dump(mode="json"))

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
                    capability_id=LOGIN_TESTING_METADATA.capability_id,
                    is_valid=False,
                    valid_scenarios=[],
                    rejected_scenarios=redact_sensitive_data(valid_scenarios) + rejected_scenarios,
                    errors=errors,
                )

        return CapabilityValidationResult(
            capability_id=LOGIN_TESTING_METADATA.capability_id,
            is_valid=len(errors) == 0 and len(valid_scenarios) > 0,
            valid_scenarios=valid_scenarios,
            rejected_scenarios=rejected_scenarios,
            errors=errors,
        )

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult:
        """Execute an approved login/auth FunctionalTestCase via FrontendExecutor."""
        if self.db is None and self._executor_factory is None:
            raise ValueError("Database session 'db' or executor_factory is required for login execution.")

        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise ValueError(f"Project {ctx.project_id} is required for login execution.")

        enforce_verified_target(
            project,
            target_url=ctx.target_url,
            require_verified_target=bool(ctx.options.get("require_verified_target", False)),
            db=self.db,
            expected_project_id=ctx.project_id,
        )

        tc_model = FunctionalTestCase.model_validate(ctx.scenario)
        _audit_serialized_case_for_secrets(tc_model)

        delivery_raw = ctx.options.get("delivery_config")
        delivery_cfg = (
            delivery_raw
            if isinstance(delivery_raw, VerifiedDeliveryConfig)
            else (
                VerifiedDeliveryConfig.model_validate(delivery_raw)
                if delivery_raw is not None
                else None
            )
        )
        _validate_safe_notification_config(tc_model, delivery_config=delivery_cfg)

        test_case = ctx.options.get("test_case")
        if test_case is None:
            sdef = tc_model.to_structured_definition()
            sdef["start_url"] = ctx.target_url
            test_case = TestCase(
                project_id=ctx.project_id,
                module_type="frontend",
                title=f"[{tc_model.test_case_id}] {tc_model.title}"[:255],
                description=tc_model.description,
                category=tc_model.test_type,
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
                module_type="frontend",
                auth_profile_id=ctx.auth_profile_id,
                browser=ctx.browser,
                viewport_width=ctx.viewport_width,
                viewport_height=ctx.viewport_height,
                status="queued",
                total_tests=1,
                created_by=user_id,
            )
            if self.db is not None:
                self.db.add(test_run)
                self.db.commit()
                self.db.refresh(test_run)

        executor = (
            self._executor_factory(self.db)  # type: ignore[arg-type]
            if self._executor_factory is not None
            else FrontendExecutor(self.db)  # type: ignore[arg-type]
        )
        defer_finalization = (
            bool(ctx.options.get("defer_run_finalization", False))
            and ctx.options.get("test_run") is not None
        )
        exec_kwargs: dict[str, Any] = {
            "auth_profile": auth_profile,
            "confirm_destructive": ctx.confirm_destructive,
            "allow_local": ctx.allow_local,
            "browser_config": ctx.options.get("browser_config"),
        }
        if defer_finalization:
            exec_kwargs["finalize_run"] = False
        completed_run = executor.execute_run(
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

        return CapabilityExecutionResult(
            capability_id=LOGIN_TESTING_METADATA.capability_id,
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
                    "module": tc_model.module,
                    "feature": tc_model.feature,
                    "user_role": tc_model.user_role,
                }
            ),
        )

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]:
        """Summarize login & authentication capability execution results."""
        return {
            "capability_id": LOGIN_TESTING_METADATA.capability_id,
            "total_cases": len(results),
            "passed": sum(1 for r in results if r.functional_outcome == "PASSED"),
            "failed": sum(1 for r in results if r.functional_outcome == "FAILED"),
            "execution_errors": sum(1 for r in results if r.execution_state == "EXECUTION_ERROR"),
            "results": [r.to_redacted_summary() for r in results],
        }


def register_login_testing_capability(
    registry: CapabilityRegistry,
    **kwargs: Any,
) -> CapabilityMetadata:
    """Explicitly instantiate and register LoginTestingCapability in the supplied registry."""
    capability = LoginTestingCapability(**kwargs)
    return registry.register(capability)
