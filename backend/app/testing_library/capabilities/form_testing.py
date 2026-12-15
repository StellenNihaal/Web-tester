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
from app.schemas.test_generation import FrontendGeneratedCase
from app.security.execution_policy import enforce_test_execution_policy, enforce_verified_target
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.services.test_generator import TestGeneratorService
from app.services.test_validator import TestValidationError, validate_frontend_generation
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
from app.testing_library.registry import CapabilityRegistry

FORM_TESTING_METADATA = CapabilityMetadata(
    capability_id="form_testing",
    display_name="Form Testing",
    description=(
        "Discovers HTML/SPA forms, fields, constraints, and selectors; generates grounded "
        "positive/negative/boundary form scenarios via Gemini + RAG; and executes approved "
        "tests through FrontendExecutor."
    ),
    version="1.0.0",
    module_type="frontend",
    rag_scope="frontend",
    requires_approval=True,
    supports_destructive=True,
    supports_background_job=True,
    tags=["forms", "validation", "boundaries", "frontend", "multistep"],
)

_FORM_INTERACTION_ACTIONS = frozenset(
    {"fill", "type", "clear", "select_option", "check", "uncheck"}
)


def _extract_forms_and_selectors(pages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], set[str]]:
    forms_out: list[dict[str, Any]] = []
    selectors: set[str] = set()
    for p in pages:
        route = str(p.get("route_path") or "/")
        ie = p.get("interactive_elements") if isinstance(p.get("interactive_elements"), dict) else {}
        for form in ie.get("forms") or []:
            if not isinstance(form, dict):
                continue
            form_copy = dict(form)
            form_copy.setdefault("route_path", route)
            forms_out.append(form_copy)
            if form.get("selector"):
                selectors.add(str(form["selector"]))
            for inp in form.get("inputs") or []:
                if isinstance(inp, dict):
                    if inp.get("selector"):
                        selectors.add(str(inp["selector"]))
                    if inp.get("name"):
                        selectors.add(f"[name='{inp['name']}']")
                        selectors.add(f'[name="{inp["name"]}"]')
                    if inp.get("id"):
                        selectors.add(f"#{inp['id']}")
        for inp in ie.get("standalone_inputs") or []:
            if isinstance(inp, dict):
                if inp.get("selector"):
                    selectors.add(str(inp["selector"]))
                if inp.get("id"):
                    selectors.add(f"#{inp['id']}")
        for btn in ie.get("buttons") or []:
            if isinstance(btn, dict):
                if btn.get("selector"):
                    selectors.add(str(btn["selector"]))
                if btn.get("id"):
                    selectors.add(f"#{btn['id']}")
    return forms_out, selectors


def _page_to_dict(p: Any) -> dict[str, Any]:
    url = str(getattr(p, "url", "") or "")
    route_path = getattr(p, "route_path", None)
    if not route_path and url:
        parsed = urlparse(url)
        route_path = parsed.path or "/"
    return {
        "id": getattr(p, "id", None),
        "route_path": str(route_path or "/"),
        "url": redact_url(url) if url else "",
        "title": getattr(p, "title", None),
        "http_status": getattr(p, "http_status", None),
        "requires_auth": bool(getattr(p, "requires_auth", False)),
        "interactive_elements": redact_sensitive_data(getattr(p, "interactive_elements", None) or {}),
    }


def _to_page_proxy(raw: dict[str, Any]) -> Any:
    return SimpleNamespace(
        route_path=str(raw.get("route_path", "/")),
        url=str(raw.get("url", "")),
        title=raw.get("title"),
        http_status=raw.get("http_status"),
        requires_auth=bool(raw.get("requires_auth", False)),
        interactive_elements=raw.get("interactive_elements") or {},
    )


class FormTestingCapability:
    """TestingCapability adapter delegating to website_analyzer, TestGeneratorService, validate_frontend_generation, and FrontendExecutor."""

    def __init__(
        self,
        *,
        db: Session | None = None,
        llm_client: Any | None = None,
        rag_retriever: Any | None = None,
        analyze_fn: Callable[..., Any] | None = None,
        generator_service_factory: Callable[..., TestGeneratorService] | None = None,
        validator_fn: Callable[[Any, list[Any]], list[FrontendGeneratedCase]] | None = None,
        executor_factory: Callable[[Session], FrontendExecutor] | None = None,
        browser_manager: BrowserManager | None = None,
    ) -> None:
        self.db = db
        self.llm_client = llm_client
        self.rag_retriever = rag_retriever
        self._analyze_fn = analyze_fn or analyze_page
        self._generator_service_factory = generator_service_factory
        self._validator_fn = validator_fn or validate_frontend_generation
        self._executor_factory = executor_factory
        self._browser_manager = browser_manager

    @property
    def metadata(self) -> CapabilityMetadata:
        return FORM_TESTING_METADATA

    def _resolve_project(self, project_id: int, options: dict[str, Any]) -> Project | None:
        proj = options.get("project")
        if proj is not None:
            return proj
        if self.db is not None:
            return self.db.query(Project).filter(Project.id == project_id).first()
        return None

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult:
        """Discover pages, forms, fields, constraints, and selectors without submitting forms."""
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
            analyzed = self._analyze_fn(
                ctx.options["page"],
                ctx.options.get("http_status", 200),
                max_scrolls=int(ctx.options.get("max_scrolls", 2)),
            )
            pages_raw = [analyzed]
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
                analyzed = self._analyze_fn(
                    page,
                    getattr(nav_res, "http_status", 200),
                    max_scrolls=int(ctx.options.get("max_scrolls", 2)),
                )
                pages_raw = [analyzed]
            finally:
                PageManager.close_page(page)
                ctx_mgr.close_context(context)
                if owns_bm:
                    bm.stop()

        page_dicts = [_page_to_dict(p) for p in pages_raw]
        forms, selectors = _extract_forms_and_selectors(page_dicts)
        if not forms:
            warnings.append("No forms discovered on inspected page(s).")

        return CapabilityDiscoveryResult(
            capability_id=FORM_TESTING_METADATA.capability_id,
            project_id=ctx.project_id,
            target_url=redact_url(validated_url),
            discovered_artifacts={
                "pages": page_dicts,
                "forms": forms,
                "selectors": sorted(selectors),
            },
            warnings=warnings,
            metadata={"page_count": len(page_dicts), "form_count": len(forms)},
        )

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult:
        """Delegate form test generation to TestGeneratorService.generate_frontend_tests()."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise ValueError(f"Project {ctx.project_id} is required for form test generation.")
        if self.db is None and self._generator_service_factory is None:
            raise ValueError("Database session 'db' or generator_service_factory is required.")

        if self._generator_service_factory is not None:
            gen_svc = self._generator_service_factory(
                self.db,
                llm_client=self.llm_client,
                rag_retriever=self.rag_retriever,
                rag_enabled=ctx.rag_enabled,
            )
        else:
            gen_svc = TestGeneratorService(
                self.db,  # type: ignore[arg-type]
                llm_client=self.llm_client,
                rag_retriever=self.rag_retriever,
                rag_enabled=ctx.rag_enabled,
            )

        focus = ctx.focus or (
            "form validation, required and optional fields, invalid formats, "
            "empty values, boundary values, dependencies, and submission behavior"
        )
        cases = gen_svc.generate_frontend_tests(
            project,
            max_cases=ctx.max_cases,
            focus=focus,
            progress_cb=ctx.options.get("progress_cb"),
        )

        scenarios: list[dict[str, Any]] = []
        rag_used = False
        rag_method: str | None = None
        rag_attribution: list[dict[str, Any]] = []
        rag_confidence: float | None = None
        assumptions: list[str] = []

        for tc in cases:
            sdef = dict(tc.structured_definition or {})
            rag_meta = sdef.get("rag_metadata") if isinstance(sdef.get("rag_metadata"), dict) else {}
            if rag_meta.get("rag_used"):
                rag_used = True
                rag_method = rag_meta.get("rag_retrieval_method") or rag_method
                if not rag_attribution:
                    rag_attribution = list(rag_meta.get("rag_attribution") or [])
                if rag_confidence is None:
                    rag_confidence = rag_meta.get("rag_confidence")
            for a in rag_meta.get("assumptions") or []:
                if a not in assumptions:
                    assumptions.append(a)

            scenarios.append(
                {
                    "test_case_db_id": getattr(tc, "id", None),
                    "test_case_id": sdef.get("test_case_id") or f"FE-{getattr(tc, 'id', 0):03d}",
                    "title": tc.title,
                    "description": tc.description,
                    "category": tc.category,
                    "priority": sdef.get("priority", "P2"),
                    "severity": tc.severity,
                    "is_destructive": bool(tc.is_destructive),
                    "target_route": getattr(tc, "target_identifier", None) or sdef.get("start_url") or "/",
                    "preconditions": list(sdef.get("preconditions") or []),
                    "steps": list(sdef.get("steps") or []),
                    "checks": sdef.get("checks") or {},
                    "expected_result": tc.expected_result,
                    "approval_status": tc.approval_status,
                }
            )

        return CapabilityGenerationResult(
            capability_id=FORM_TESTING_METADATA.capability_id,
            project_id=ctx.project_id,
            scenarios=scenarios,
            ai_assisted=True,
            rag_used=rag_used,
            rag_retrieval_method=rag_method,
            rag_attribution=rag_attribution,
            rag_confidence=rag_confidence,
            assumptions=assumptions,
        )

    def validate(
        self,
        scenarios: list[dict[str, Any]],
        discovery_result: CapabilityDiscoveryResult,
    ) -> CapabilityValidationResult:
        """Validate frontend form scenarios, route/selector grounding, and execution policy."""
        raw_pages = discovery_result.discovered_artifacts.get("pages") or []
        if not raw_pages:
            return CapabilityValidationResult(
                capability_id=FORM_TESTING_METADATA.capability_id,
                is_valid=False,
                rejected_scenarios=redact_sensitive_data(list(scenarios)),
                errors=["Discovery result contains no discovered pages for form validation."],
            )
        pages = [_to_page_proxy(p) for p in raw_pages]
        known_selectors = set(discovery_result.discovered_artifacts.get("selectors") or [])

        valid_scenarios: list[dict[str, Any]] = []
        rejected_scenarios: list[dict[str, Any]] = []
        errors: list[str] = []

        for raw in scenarios:
            candidate = {
                "test_case_id": raw.get("test_case_id"),
                "title": raw.get("title"),
                "description": raw.get("description"),
                "category": raw.get("category"),
                "priority": raw.get("priority", "P2"),
                "severity": raw.get("severity", "medium"),
                "target_route": raw.get("target_route"),
                "preconditions": raw.get("preconditions", []),
                "steps": raw.get("steps", []),
                "expected_result": raw.get("expected_result"),
                "checks": raw.get("checks", {}),
            }
            try:
                self._validator_fn({"test_cases": [candidate]}, pages)
            except (TestValidationError, Exception) as exc:
                rejected_scenarios.append(redact_sensitive_data(raw))
                errors.append(str(redact_sensitive_data(str(exc))))
                continue

            # Ground form-interaction selectors against discovered selectors when available
            if known_selectors:
                bad_sel = None
                for step in raw.get("steps") or []:
                    if not isinstance(step, dict):
                        continue
                    act = str(step.get("action") or "").lower()
                    sel = step.get("selector")
                    if act in _FORM_INTERACTION_ACTIONS and sel and sel not in known_selectors:
                        bad_sel = sel
                        break
                if bad_sel is not None:
                    rejected_scenarios.append(redact_sensitive_data(raw))
                    errors.append(
                        f"Scenario '{raw.get('test_case_id')}' references undiscovered form selector '{bad_sel}'."
                    )
                    continue

            valid_scenarios.append(raw)

        meta = discovery_result.metadata or {}
        project = meta.get("project")
        if project is not None and valid_scenarios:
            from app.database.base import utc_now

            tc_proxies = [
                SimpleNamespace(
                    id=s.get("test_case_db_id") or idx + 1,
                    project_id=discovery_result.project_id,
                    approval_status=s.get("approval_status", "pending"),
                    approved_at=s.get("approved_at") or (utc_now() if s.get("approval_status") == "approved" else None),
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
                    capability_id=FORM_TESTING_METADATA.capability_id,
                    is_valid=False,
                    valid_scenarios=[],
                    rejected_scenarios=redact_sensitive_data(valid_scenarios) + rejected_scenarios,
                    errors=errors,
                )

        return CapabilityValidationResult(
            capability_id=FORM_TESTING_METADATA.capability_id,
            is_valid=len(errors) == 0 and len(valid_scenarios) > 0,
            valid_scenarios=valid_scenarios,
            rejected_scenarios=rejected_scenarios,
            errors=errors,
        )

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult:
        """Execute an approved form test case via FrontendExecutor."""
        if self.db is None and self._executor_factory is None:
            raise ValueError("Database session 'db' or executor_factory is required for form execution.")

        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise ValueError(f"Project {ctx.project_id} is required for form execution.")

        enforce_verified_target(
            project,
            target_url=ctx.target_url,
            require_verified_target=bool(ctx.options.get("require_verified_target", False)),
            db=self.db,
            expected_project_id=ctx.project_id,
        )

        test_case = ctx.options.get("test_case")
        if test_case is None and self.db is not None and ctx.scenario.get("test_case_db_id"):
            test_case = (
                self.db.query(TestCase)
                .filter(
                    TestCase.id == int(ctx.scenario["test_case_db_id"]),
                    TestCase.project_id == ctx.project_id,
                )
                .first()
            )
        if test_case is None:
            route = str(ctx.scenario.get("target_route") or "/")
            test_case = TestCase(
                project_id=ctx.project_id,
                module_type="frontend",
                title=str(ctx.scenario.get("title") or f"[{ctx.scenario.get('test_case_id', 'FE-001')}] Form Test")[:255],
                description=str(ctx.scenario.get("description") or "Form test scenario"),
                category=str(ctx.scenario.get("category") or "functional"),
                severity=str(ctx.scenario.get("severity") or "medium"),
                target_identifier=route[:512],
                is_destructive=bool(ctx.scenario.get("is_destructive", False)),
                structured_definition={
                    "test_case_id": ctx.scenario.get("test_case_id", "FE-001"),
                    "start_url": route,
                    "steps": ctx.scenario.get("steps") or [],
                    "checks": ctx.scenario.get("checks") or {},
                },
                expected_result=str(ctx.scenario.get("expected_result") or "Expected form behavior"),
                approval_status=str(ctx.scenario.get("approval_status") or "pending"),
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
                    {
                        "artifact_type": getattr(art, "artifact_type", None),
                        "file_path": getattr(art, "file_path", None),
                    }
                )
        elif result_row is not None and self.db is not None and getattr(result_row, "id", None):
            arts = (
                self.db.query(EvidenceArtifact)
                .filter(EvidenceArtifact.test_result_id == result_row.id)
                .all()
            )
            for art in arts:
                evidence_refs.append(
                    {"artifact_type": art.artifact_type, "file_path": art.file_path}
                )

        raw_status = getattr(result_row, "status", None) or (
            "passed" if getattr(completed_run, "passed_tests", 0) > 0 else "error"
        )
        exec_state: CapabilityExecutionState = (
            "EXECUTION_ERROR" if raw_status == "error" else "COMPLETED"
        )
        func_outcome: CapabilityFunctionalOutcome = (
            "PASSED" if raw_status == "passed" else ("INCONCLUSIVE" if raw_status == "error" else "FAILED")
        )
        bug_cls: Optional[CapabilityBugClassification] = (
            None
            if func_outcome == "PASSED"
            else ("INFRASTRUCTURE_ERROR" if exec_state == "EXECUTION_ERROR" else "POTENTIAL_BUG")
        )

        scenario_id = str(ctx.scenario.get("test_case_id") or f"FE-{getattr(test_case, 'id', 0) or 1:03d}")
        return CapabilityExecutionResult(
            capability_id=FORM_TESTING_METADATA.capability_id,
            scenario_id=scenario_id,
            execution_state=exec_state,
            functional_outcome=func_outcome,
            bug_classification=bug_cls,
            expected_outcome=str(getattr(test_case, "expected_result", "")),
            actual_outcome=redact_sensitive_data(getattr(result_row, "error_description", None) or raw_status),
            duration_ms=int(getattr(result_row, "duration_ms", 0) or 0),
            final_url=redact_url(ctx.target_url),
            error_message=redact_sensitive_data(getattr(result_row, "error_description", None)),
            evidence_refs=redact_sensitive_data(evidence_refs),
            details=redact_sensitive_data(
                {
                    "test_run_id": getattr(completed_run, "id", None),
                    "test_result_id": getattr(result_row, "id", None),
                    "target_identifier": getattr(test_case, "target_identifier", None),
                    "is_destructive": bool(getattr(test_case, "is_destructive", False)),
                    "console_errors": getattr(result_row, "console_errors", None) or [],
                    "network_errors": getattr(result_row, "network_errors", None) or [],
                }
            ),
        )

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]:
        """Summarize form capability execution results for reporting."""
        return {
            "capability_id": FORM_TESTING_METADATA.capability_id,
            "total_cases": len(results),
            "passed": sum(1 for r in results if r.functional_outcome == "PASSED"),
            "failed": sum(1 for r in results if r.functional_outcome == "FAILED"),
            "execution_errors": sum(1 for r in results if r.execution_state == "EXECUTION_ERROR"),
            "results": [r.to_redacted_summary() for r in results],
        }


def register_form_testing_capability(
    registry: CapabilityRegistry,
    **kwargs: Any,
) -> CapabilityMetadata:
    """Explicitly instantiate and register FormTestingCapability in the supplied registry."""
    capability = FormTestingCapability(**kwargs)
    return registry.register(capability)
