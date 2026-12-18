from types import SimpleNamespace
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.automation.api_executor import ApiExecutor
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredEndpoint
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.schemas.api_discovery import ManualEndpointItem
from app.schemas.test_generation import BackendGeneratedCase
from app.security.execution_policy import enforce_test_execution_policy, enforce_verified_target
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.services.api_discovery import ApiDiscoveryService
from app.services.test_generator import TestGeneratorService
from app.services.test_validator import TestValidationError, validate_backend_generation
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
from app.testing_library.scenario_model import FunctionalTestCase

API_TESTING_METADATA = CapabilityMetadata(
    capability_id="api_testing",
    display_name="Backend API Testing",
    description=(
        "Discovers REST API endpoints (OpenAPI, Postman, browser network, manual), "
        "generates grounded backend API test cases via Gemini + RAG, and executes "
        "approved requests through Playwright APIRequestContext."
    ),
    version="1.0.0",
    module_type="backend",
    rag_scope="backend",
    requires_approval=True,
    supports_destructive=True,
    supports_background_job=True,
    tags=["api", "openapi", "postman", "rest", "backend"],
)


def _endpoint_to_dict(ep: Any) -> dict[str, Any]:
    if isinstance(ep, dict):
        return {
            "id": ep.get("id"),
            "source": ep.get("source", "manual"),
            "method": str(ep.get("method", "GET")).upper(),
            "path": str(ep.get("path", "/")),
            "full_url": redact_url(str(ep.get("full_url", ""))),
            "summary": ep.get("summary"),
            "auth_required": bool(ep.get("auth_required", False)),
            "is_destructive": bool(ep.get("is_destructive", False)),
            "request_schema": redact_sensitive_data(ep.get("request_schema")),
            "response_schema": redact_sensitive_data(ep.get("response_schema")),
            "headers_template": redact_sensitive_data(ep.get("headers_template")),
        }
    return {
        "id": getattr(ep, "id", None),
        "source": getattr(ep, "source", "manual"),
        "method": str(getattr(ep, "method", "GET")).upper(),
        "path": str(getattr(ep, "path", "/")),
        "full_url": redact_url(str(getattr(ep, "full_url", ""))),
        "summary": getattr(ep, "summary", None),
        "auth_required": bool(getattr(ep, "auth_required", False)),
        "is_destructive": bool(getattr(ep, "is_destructive", False)),
        "request_schema": redact_sensitive_data(getattr(ep, "request_schema", None)),
        "response_schema": redact_sensitive_data(getattr(ep, "response_schema", None)),
        "headers_template": redact_sensitive_data(getattr(ep, "headers_template", None)),
    }


def _to_discovered_endpoint_proxy(raw: dict[str, Any]) -> Any:
    return SimpleNamespace(
        method=str(raw.get("method", "GET")).upper(),
        path=str(raw.get("path", "")),
        full_url=str(raw.get("full_url", "")),
        summary=raw.get("summary"),
        auth_required=bool(raw.get("auth_required", False)),
        is_destructive=bool(raw.get("is_destructive", False)),
        request_schema=raw.get("request_schema"),
        response_schema=raw.get("response_schema"),
    )


class ApiTestingCapability:
    """TestingCapability adapter delegating to ApiDiscoveryService, TestGeneratorService, validate_backend_generation, and ApiExecutor."""

    def __init__(
        self,
        *,
        db: Session | None = None,
        llm_client: Any | None = None,
        rag_retriever: Any | None = None,
        discovery_service_factory: Callable[[Session], ApiDiscoveryService] | None = None,
        generator_service_factory: Callable[..., TestGeneratorService] | None = None,
        validator_fn: Callable[[Any, list[Any]], list[BackendGeneratedCase]] | None = None,
        executor_factory: Callable[[Session], ApiExecutor] | None = None,
    ) -> None:
        self.db = db
        self.llm_client = llm_client
        self.rag_retriever = rag_retriever
        self._discovery_service_factory = discovery_service_factory
        self._generator_service_factory = generator_service_factory
        self._validator_fn = validator_fn or validate_backend_generation
        self._executor_factory = executor_factory

    @property
    def metadata(self) -> CapabilityMetadata:
        return API_TESTING_METADATA

    def _resolve_project(self, project_id: int, options: dict[str, Any]) -> Project | None:
        proj = options.get("project")
        if proj is not None:
            return proj
        if self.db is not None:
            return self.db.query(Project).filter(Project.id == project_id).first()
        return None

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult:
        """Delegate API discovery to ApiDiscoveryService without inventing endpoints."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        allow_local = bool(ctx.options.get("allow_local", False))
        allowed_domains = getattr(project, "allowed_domains", None) if project is not None else None
        validated_url = validate_target_url(
            ctx.target_url, allowed_domains=allowed_domains, allow_local=allow_local
        )

        source = str(ctx.options.get("source") or "existing").strip().lower()
        endpoints: list[Any] = []
        warnings: list[str] = []

        if "endpoints" in ctx.options and isinstance(ctx.options["endpoints"], list):
            endpoints = list(ctx.options["endpoints"])
        else:
            if self.db is None and self._discovery_service_factory is None:
                raise ValueError("Database session 'db' or discovery_service_factory is required for API discovery.")
            if project is None:
                raise ValueError(f"Project {ctx.project_id} is required for API discovery.")

            disc_svc = (
                self._discovery_service_factory(self.db)  # type: ignore[arg-type]
                if self._discovery_service_factory is not None
                else ApiDiscoveryService(self.db)  # type: ignore[arg-type]
            )
            if source == "openapi":
                endpoints = disc_svc.import_openapi(
                    project,
                    swagger_url=ctx.options.get("swagger_url"),
                    spec_content=ctx.options.get("spec_content"),
                    allow_local=allow_local,
                )
            elif source == "postman":
                endpoints = disc_svc.import_postman(
                    project, ctx.options.get("postman_collection") or {}
                )
            elif source == "browser_network":
                endpoints = disc_svc.capture_browser_network(
                    project,
                    start_url=validated_url,
                    max_depth=ctx.max_depth,
                    max_pages=ctx.max_pages,
                    timeout_ms=ctx.timeout_ms,
                    allow_local=allow_local,
                )
            elif source == "manual":
                raw_items = ctx.options.get("manual_endpoints") or []
                items = [
                    item if isinstance(item, ManualEndpointItem) else ManualEndpointItem.model_validate(item)
                    for item in raw_items
                ]
                endpoints = disc_svc.add_manual_endpoints(project, items)
            elif source == "existing" and self.db is not None:
                endpoints = (
                    self.db.query(DiscoveredEndpoint)
                    .filter(DiscoveredEndpoint.project_id == project.id)
                    .order_by(DiscoveredEndpoint.id.asc())
                    .all()
                )
            else:
                raise ValueError(f"Unsupported API discovery source '{source}'.")

        if not endpoints:
            warnings.append("No API endpoints discovered.")

        return CapabilityDiscoveryResult(
            capability_id=API_TESTING_METADATA.capability_id,
            project_id=ctx.project_id,
            target_url=redact_url(validated_url),
            discovered_artifacts={
                "source": source,
                "endpoints": [_endpoint_to_dict(ep) for ep in endpoints],
            },
            warnings=warnings,
            metadata={"endpoint_count": len(endpoints)},
        )

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult:
        """Delegate backend API test generation to TestGeneratorService.generate_backend_tests()."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise ValueError(f"Project {ctx.project_id} is required for API test generation.")
        if self.db is None and self._generator_service_factory is None:
            raise ValueError("Database session 'db' or generator_service_factory is required for API test generation.")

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

        cases = gen_svc.generate_backend_tests(
            project,
            max_cases=ctx.max_cases,
            focus=ctx.focus,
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
                    "test_case_id": sdef.get("test_case_id") or f"BE-{getattr(tc, 'id', 0):03d}",
                    "title": tc.title,
                    "description": tc.description,
                    "category": tc.category,
                    "priority": sdef.get("priority", "P2"),
                    "severity": tc.severity,
                    "is_destructive": bool(tc.is_destructive),
                    "preconditions": list(sdef.get("preconditions") or []),
                    "request": sdef.get("request") or {},
                    "assertions": sdef.get("assertions") or {},
                    "expected_result": tc.expected_result,
                    "approval_status": tc.approval_status,
                }
            )

        return CapabilityGenerationResult(
            capability_id=API_TESTING_METADATA.capability_id,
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
        """Validate backend scenarios against Pydantic schemas, code-injection checks, and discovered endpoints."""
        raw_eps = discovery_result.discovered_artifacts.get("endpoints") or []
        if not raw_eps:
            return CapabilityValidationResult(
                capability_id=API_TESTING_METADATA.capability_id,
                is_valid=False,
                rejected_scenarios=redact_sensitive_data(list(scenarios)),
                errors=["Discovery result contains no discovered endpoints for backend validation."],
            )
        endpoints = [_to_discovered_endpoint_proxy(ep) for ep in raw_eps]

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
                "is_destructive": bool(raw.get("is_destructive", False)),
                "preconditions": raw.get("preconditions", []),
                "request": raw.get("request"),
                "assertions": raw.get("assertions"),
                "expected_result": raw.get("expected_result"),
            }
            try:
                validated_list = self._validator_fn({"test_cases": [candidate]}, endpoints)
                if validated_list:
                    valid_scenarios.append(raw)
            except (TestValidationError, Exception) as exc:
                rejected_scenarios.append(redact_sensitive_data(raw))
                errors.append(str(redact_sensitive_data(str(exc))))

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
                    is_destructive=bool(
                        s.get("is_destructive")
                        or str((s.get("request") or {}).get("method", "")).upper() == "DELETE"
                    ),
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
                    capability_id=API_TESTING_METADATA.capability_id,
                    is_valid=False,
                    valid_scenarios=[],
                    rejected_scenarios=redact_sensitive_data(valid_scenarios) + rejected_scenarios,
                    errors=errors,
                )

        return CapabilityValidationResult(
            capability_id=API_TESTING_METADATA.capability_id,
            is_valid=len(errors) == 0 and len(valid_scenarios) > 0,
            valid_scenarios=valid_scenarios,
            rejected_scenarios=rejected_scenarios,
            errors=errors,
        )

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult:
        """Execute an approved backend API test case via ApiExecutor."""
        if self.db is None and self._executor_factory is None:
            raise ValueError("Database session 'db' or executor_factory is required for API execution.")

        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise ValueError(f"Project {ctx.project_id} is required for API execution.")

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
            # Nothing is filled in here: ApiExecutor reports a missing request or assertion.
            if not ctx.scenario.get("request") and ctx.scenario.get("steps"):
                definition = FunctionalTestCase.model_validate(ctx.scenario).to_structured_definition()
            else:
                definition = {
                    "test_case_id": ctx.scenario.get("test_case_id", "BE-001"),
                    "request": ctx.scenario.get("request") or {},
                    "assertions": ctx.scenario.get("assertions") or {},
                }
            req = definition.get("request") or {}
            method = str(req.get("method") or "").upper()
            test_case = TestCase(
                project_id=ctx.project_id,
                module_type="backend",
                title=str(ctx.scenario.get("title") or f"[{ctx.scenario.get('test_case_id', 'BE-001')}] API Test")[:255],
                description=str(ctx.scenario.get("description") or "API test scenario"),
                category=str(ctx.scenario.get("category") or "functional"),
                severity=str(ctx.scenario.get("severity") or "medium"),
                target_identifier=f"{method} {req.get('path') or ''}".strip()[:512],
                is_destructive=bool(ctx.scenario.get("is_destructive") or method == "DELETE"),
                structured_definition=definition,
                expected_result=str(ctx.scenario.get("expected_result") or "Expected API response"),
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
                module_type="backend",
                auth_profile_id=ctx.auth_profile_id,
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
            else ApiExecutor(self.db)  # type: ignore[arg-type]
        )
        defer_finalization = (
            bool(ctx.options.get("defer_run_finalization", False))
            and ctx.options.get("test_run") is not None
        )
        exec_kwargs: dict[str, Any] = {
            "auth_profile": auth_profile,
            "confirm_destructive": ctx.confirm_destructive,
            "allow_local": ctx.allow_local,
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

        req_sent = getattr(result_row, "redacted_request", None) or getattr(result_row, "api_request_sent", None) or {}
        resp_recv = (
            getattr(result_row, "response_snapshot", None) or getattr(result_row, "api_response_received", None) or {}
        )
        scenario_id = str(ctx.scenario.get("test_case_id") or f"BE-{getattr(test_case, 'id', 0) or 1:03d}")

        return CapabilityExecutionResult(
            capability_id=API_TESTING_METADATA.capability_id,
            scenario_id=scenario_id,
            execution_state=exec_state,
            functional_outcome=func_outcome,
            bug_classification=bug_cls,
            expected_outcome=str(getattr(test_case, "expected_result", "")),
            actual_outcome=redact_sensitive_data(
                getattr(result_row, "error_description", None)
                or f"HTTP {resp_recv.get('status', 'N/A')}"
            ),
            duration_ms=int(getattr(result_row, "duration_ms", 0) or 0),
            final_url=redact_url(str(req_sent.get("url"))) if req_sent.get("url") else None,
            error_message=redact_sensitive_data(getattr(result_row, "error_description", None)),
            evidence_refs=[],
            details=redact_sensitive_data(
                {
                    "test_run_id": getattr(completed_run, "id", None),
                    "test_result_id": getattr(result_row, "id", None),
                    "target_identifier": getattr(test_case, "target_identifier", None),
                    "is_destructive": bool(getattr(test_case, "is_destructive", False)),
                    "api_request_sent": req_sent,
                    "api_response_received": resp_recv,
                }
            ),
        )

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]:
        """Summarize backend API capability execution results for reporting."""
        return {
            "capability_id": API_TESTING_METADATA.capability_id,
            "total_cases": len(results),
            "passed": sum(1 for r in results if r.functional_outcome == "PASSED"),
            "failed": sum(1 for r in results if r.functional_outcome == "FAILED"),
            "execution_errors": sum(1 for r in results if r.execution_state == "EXECUTION_ERROR"),
            "destructive_cases": sum(
                1 for r in results if (r.details or {}).get("is_destructive") is True
            ),
            "results": [r.to_redacted_summary() for r in results],
        }


def register_api_testing_capability(
    registry: CapabilityRegistry,
    **kwargs: Any,
) -> CapabilityMetadata:
    """Explicitly instantiate and register ApiTestingCapability in the supplied registry."""
    capability = ApiTestingCapability(**kwargs)
    return registry.register(capability)
