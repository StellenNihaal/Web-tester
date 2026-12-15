from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.automation.browser_engine import BrowserConfig, BrowserContextManager, BrowserManager, PageManager
from app.automation.playwright_services import NavigationService
from app.models.project import Project
from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupExecutionResult,
    AutoSignupScenario,
    SignupFormSchema,
    VerifiedDeliveryConfig,
)
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.services.auto_signup_batch_service import (
    AutoSignupBatchService,
    _validate_delivery_policy,
    validate_batch_safety,
)
from app.services.auto_signup_data_generator import AutoSignupDataGenerator
from app.services.auto_signup_executor import (
    AutoSignupAuthorizationError,
    AutoSignupExecutor,
    scrub_scenario_secrets,
)
from app.services.auto_signup_scenario_generator import AutoSignupScenarioGenerator
from app.services.website_analyzer import discover_signup_form
from app.testing_library.contracts import (
    CapabilityBugClassification,
    CapabilityDiscoveryInput,
    CapabilityDiscoveryResult,
    CapabilityExecutionInput,
    CapabilityExecutionResult,
    CapabilityGenerationInput,
    CapabilityGenerationResult,
    CapabilityMetadata,
    CapabilityValidationResult,
)
from app.testing_library.registry import CapabilityRegistry

AUTO_SIGNUP_METADATA = CapabilityMetadata(
    capability_id="auto_signup",
    display_name="Auto Signup Testing",
    description=(
        "Discovers single/multi-step signup forms, generates grounded positive/negative "
        "datasets and scenarios, and executes authorized Playwright signup verification."
    ),
    version="1.0.0",
    module_type="frontend",
    rag_scope="auto_signup",
    requires_approval=True,
    supports_destructive=False,
    supports_background_job=True,
    tags=["signup", "forms", "multistep", "validation", "tenant_redirect"],
)


def _map_outcome_to_bug_classification(
    res: AutoSignupExecutionResult,
) -> Optional[CapabilityBugClassification]:
    if res.functional_outcome == "PASSED":
        return None
    if res.execution_state == "EXECUTION_ERROR":
        return "INFRASTRUCTURE_ERROR"
    if res.intervention_required or res.outcome_classification == "BLOCKED_REQUIRES_INTERVENTION":
        return "BLOCKED"
    if res.functional_outcome == "INCONCLUSIVE":
        return "INCONCLUSIVE"
    if res.functional_outcome == "FAILED":
        return "POTENTIAL_BUG"
    return "INCONCLUSIVE"


class AutoSignupCapability:
    """TestingCapability adapter delegating to existing Auto Signup discovery, generation, execution, and batch services."""

    def __init__(
        self,
        *,
        db: Session | None = None,
        llm_client: Any | None = None,
        rag_retriever: Any | None = None,
        test_email_domain: str = "example.test",
        discover_fn: Callable[..., SignupFormSchema] | None = None,
        data_generator_factory: Callable[..., AutoSignupDataGenerator] | None = None,
        scenario_generator_factory: Callable[..., AutoSignupScenarioGenerator] | None = None,
        executor_factory: Callable[[], AutoSignupExecutor] | None = None,
        batch_service_factory: Callable[[Session], AutoSignupBatchService] | None = None,
        browser_manager: BrowserManager | None = None,
    ) -> None:
        self.db = db
        self.llm_client = llm_client
        self.rag_retriever = rag_retriever
        self.test_email_domain = test_email_domain
        self._discover_fn = discover_fn or discover_signup_form
        self._data_generator_factory = data_generator_factory
        self._scenario_generator_factory = scenario_generator_factory
        self._executor_factory = executor_factory
        self._batch_service_factory = batch_service_factory
        self._browser_manager = browser_manager

    @property
    def metadata(self) -> CapabilityMetadata:
        return AUTO_SIGNUP_METADATA

    def _resolve_project(self, project_id: int, options: dict[str, Any]) -> Project | None:
        proj = options.get("project")
        if proj is not None:
            return proj
        if self.db is not None:
            return self.db.query(Project).filter(Project.id == project_id).first()
        return None

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult:
        """Discover signup form schema via discover_signup_form() and tenant-aware navigation."""
        project = self._resolve_project(ctx.project_id, ctx.options)
        allow_local = bool(ctx.options.get("allow_local", False))
        allowed_domains = getattr(project, "allowed_domains", None) if project is not None else None
        validate_target_url(ctx.target_url, allowed_domains=allowed_domains, allow_local=allow_local)

        max_steps = int(ctx.options.get("max_steps", 5))
        probe_dynamic = bool(ctx.options.get("probe_dynamic", True))
        supplied_page = ctx.options.get("page")

        redirect_info_dict: dict[str, Any] | None = None
        if supplied_page is not None:
            form_schema = self._discover_fn(
                supplied_page, max_steps=max_steps, probe_dynamic=probe_dynamic
            )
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
                allowed_tenants = ctx.options.get("authorized_tenant_subdomains")
                nav_res = nav.navigate(
                    page,
                    ctx.target_url,
                    allowed_domains=allowed_domains,
                    allowed_tenant_subdomains=allowed_tenants,
                    allow_local=allow_local,
                )
                if getattr(nav_res, "tenant_redirect", None) is not None:
                    redirect_info_dict = nav_res.tenant_redirect.model_dump(mode="json")
                form_schema = self._discover_fn(
                    page, max_steps=max_steps, probe_dynamic=probe_dynamic
                )
            finally:
                PageManager.close_page(page)
                ctx_mgr.close_context(context)
                if owns_bm:
                    bm.stop()

        return CapabilityDiscoveryResult(
            capability_id=AUTO_SIGNUP_METADATA.capability_id,
            project_id=ctx.project_id,
            target_url=form_schema.page_url or ctx.target_url,
            discovered_artifacts={
                "form_schema": form_schema.model_dump(mode="json"),
                "redirect_info": redirect_info_dict,
            },
            warnings=list(form_schema.discovery_warnings),
            metadata={"total_detected_steps": form_schema.total_detected_steps},
        )

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult:
        """Delegate dataset and scenario generation to AutoSignupDataGenerator & AutoSignupScenarioGenerator."""
        raw_form = ctx.discovery_result.discovered_artifacts.get("form_schema")
        if not raw_form:
            raise ValueError("Discovery result is missing 'form_schema' artifact.")
        form = SignupFormSchema.model_validate(raw_form)

        if self._data_generator_factory is not None:
            data_gen = self._data_generator_factory()
        else:
            data_gen = AutoSignupDataGenerator(
                llm_client=self.llm_client,
                test_email_domain=self.test_email_domain,
                use_ai=ctx.use_ai,
                rag_retriever=self.rag_retriever,
                rag_enabled=ctx.rag_enabled,
                db=self.db,
                project_id=ctx.project_id,
            )

        if self._scenario_generator_factory is not None:
            scen_gen = self._scenario_generator_factory()
        else:
            scen_gen = AutoSignupScenarioGenerator(
                llm_client=self.llm_client,
                use_ai=ctx.use_ai,
                rag_retriever=self.rag_retriever,
                rag_enabled=ctx.rag_enabled,
                db=self.db,
                project_id=ctx.project_id,
            )

        data_res = data_gen.generate(form)
        scen_res = scen_gen.generate(form, data_res)

        all_datasets = [*data_res.positive_datasets, *data_res.negative_datasets]
        return CapabilityGenerationResult(
            capability_id=AUTO_SIGNUP_METADATA.capability_id,
            project_id=ctx.project_id,
            scenarios=[s.model_dump(mode="json") for s in scen_res.scenarios],
            datasets=[d.to_redacted_dict() for d in all_datasets],
            ai_assisted=scen_res.ai_assisted,
            rag_used=scen_res.rag_used,
            rag_retrieval_method=scen_res.rag_retrieval_method,
            rag_attribution=list(scen_res.rag_attribution),
            rag_confidence=scen_res.rag_confidence,
            assumptions=list(scen_res.assumptions),
            warnings=list(scen_res.warnings),
        )

    def validate(
        self,
        scenarios: list[dict[str, Any]],
        discovery_result: CapabilityDiscoveryResult,
    ) -> CapabilityValidationResult:
        """Validate scenario schemas, field grounding, and optional authorization/delivery policy."""
        raw_form = discovery_result.discovered_artifacts.get("form_schema")
        if not raw_form:
            return CapabilityValidationResult(
                capability_id=AUTO_SIGNUP_METADATA.capability_id,
                is_valid=False,
                rejected_scenarios=list(scenarios),
                errors=["Discovery result is missing 'form_schema' for Auto Signup validation."],
            )
        form = SignupFormSchema.model_validate(raw_form)
        known_fields = {f.name for f in form.fields if f.name}

        valid_dicts: list[dict[str, Any]] = []
        parsed_valid: list[AutoSignupScenario] = []
        rejected: list[dict[str, Any]] = []
        errors: list[str] = []

        for raw in scenarios:
            try:
                sc = AutoSignupScenario.model_validate(raw)
            except Exception as exc:
                rejected.append(redact_sensitive_data(raw))
                errors.append(f"Scenario schema validation failed: {redact_sensitive_data(str(exc))}")
                continue

            unknown_fields = [k for k in sc.field_values.keys() if known_fields and k not in known_fields]
            if unknown_fields:
                rejected.append(sc.to_redacted_dict())
                errors.append(
                    f"Scenario '{sc.scenario_id}' references undiscovered field(s): {unknown_fields}."
                )
                continue

            parsed_valid.append(sc)
            valid_dicts.append(sc.model_dump(mode="json"))

        meta = discovery_result.metadata or {}
        project = meta.get("project")
        raw_approval = meta.get("approval")
        if project is not None and raw_approval is not None and parsed_valid:
            try:
                approval = (
                    raw_approval
                    if isinstance(raw_approval, AutoSignupBatchApproval)
                    else AutoSignupBatchApproval.model_validate(raw_approval)
                )
                raw_delivery = meta.get("delivery_config")
                delivery = (
                    raw_delivery
                    if isinstance(raw_delivery, VerifiedDeliveryConfig)
                    else (
                        VerifiedDeliveryConfig.model_validate(raw_delivery)
                        if raw_delivery is not None
                        else None
                    )
                )
                validate_batch_safety(
                    project=project,
                    target_url=discovery_result.target_url,
                    scenarios=parsed_valid,
                    approval=approval,
                    user_id=meta.get("user_id"),
                    is_admin=bool(meta.get("is_admin", False)),
                    allow_local=bool(meta.get("allow_local", False)),
                    require_verified_target=bool(meta.get("require_verified_target", False)),
                    allow_real_email_sms=bool(meta.get("allow_real_email_sms", False)),
                    approved_test_email_domains=meta.get("approved_test_email_domains"),
                    delivery_config=delivery,
                )
            except Exception as exc:
                errors.append(str(redact_sensitive_data(str(exc))))
                return CapabilityValidationResult(
                    capability_id=AUTO_SIGNUP_METADATA.capability_id,
                    is_valid=False,
                    valid_scenarios=[],
                    rejected_scenarios=[s.to_redacted_dict() for s in parsed_valid] + rejected,
                    errors=errors,
                )

        return CapabilityValidationResult(
            capability_id=AUTO_SIGNUP_METADATA.capability_id,
            is_valid=len(errors) == 0 and len(valid_dicts) > 0,
            valid_scenarios=valid_dicts,
            rejected_scenarios=rejected,
            errors=errors,
        )

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult:
        """Execute a single Auto Signup scenario or enqueue a persistent batch job via AutoSignupBatchService."""
        if ctx.discovery_result is None or "form_schema" not in ctx.discovery_result.discovered_artifacts:
            raise ValueError("CapabilityExecutionInput requires discovery_result with 'form_schema'.")
        form = SignupFormSchema.model_validate(ctx.discovery_result.discovered_artifacts["form_schema"])

        project = self._resolve_project(ctx.project_id, ctx.options)
        if project is None:
            raise AutoSignupAuthorizationError(
                f"Project {ctx.project_id} is required for Auto Signup execution."
            )

        raw_approval = ctx.options.get("approval")
        approval: AutoSignupBatchApproval | None = None
        if raw_approval is not None:
            approval = (
                raw_approval
                if isinstance(raw_approval, AutoSignupBatchApproval)
                else AutoSignupBatchApproval.model_validate(raw_approval)
            )

        raw_delivery = ctx.options.get("delivery_config")
        delivery_config = (
            raw_delivery
            if isinstance(raw_delivery, VerifiedDeliveryConfig)
            else (
                VerifiedDeliveryConfig.model_validate(raw_delivery)
                if raw_delivery is not None
                else VerifiedDeliveryConfig(mode="non_delivery")
            )
        )

        # Batch/background delegation path
        if ctx.options.get("batch_mode"):
            if self.db is None:
                raise ValueError("Database session 'db' is required for Auto Signup batch mode.")
            if approval is None:
                raise AutoSignupAuthorizationError("Auto Signup batch mode requires an explicit AutoSignupBatchApproval.")
            raw_scenarios = ctx.options.get("scenarios") or [ctx.scenario]
            scenarios = [AutoSignupScenario.model_validate(s) for s in raw_scenarios]
            batch_svc = (
                self._batch_service_factory(self.db)
                if self._batch_service_factory is not None
                else AutoSignupBatchService(self.db)
            )
            user_id = int(ctx.options.get("user_id") or approval.requested_by_user_id)
            job = batch_svc.create_and_queue_batch(
                project=project,
                user_id=user_id,
                target_url=ctx.target_url,
                form=form,
                scenarios=scenarios,
                approval=approval,
                is_admin=bool(ctx.options.get("is_admin", False)),
                allow_local=ctx.allow_local,
                require_verified_target=bool(ctx.options.get("require_verified_target", False)),
                allow_real_email_sms=bool(ctx.options.get("allow_real_email_sms", False)),
                approved_test_email_domains=ctx.options.get("approved_test_email_domains"),
                delivery_config=delivery_config,
                enqueue_fn=ctx.options.get("enqueue_fn"),
            )
            return CapabilityExecutionResult(
                capability_id=AUTO_SIGNUP_METADATA.capability_id,
                scenario_id=f"batch:{approval.batch_id}",
                execution_state="QUEUED",
                functional_outcome="INCONCLUSIVE",
                expected_outcome="Batch queued for background Auto Signup execution",
                actual_outcome=f"BackgroundJob #{job.id} ({job.status})",
                details={
                    "job_id": job.id,
                    "batch_id": approval.batch_id,
                    "status": job.status,
                    "result_reference": redact_sensitive_data(job.result_reference or {}),
                },
            )

        # Single-scenario synchronous execution path
        scenario = AutoSignupScenario.model_validate(ctx.scenario)
        executor = (
            self._executor_factory()
            if self._executor_factory is not None
            else AutoSignupExecutor(browser_manager=self._browser_manager)
        )
        executor.verify_authorization(
            project,
            ctx.target_url,
            scenario,
            approval,
            allow_local=ctx.allow_local,
            requesting_user_id=ctx.options.get("user_id"),
            is_admin=bool(ctx.options.get("is_admin", False)),
        )
        _validate_delivery_policy(scenario, delivery_config=delivery_config)

        res = executor.execute_scenario(
            project=project,
            target_url=ctx.target_url,
            form=form,
            scenario=scenario,
            approval=approval,
            allow_local=ctx.allow_local,
            test_result=ctx.options.get("test_result"),
            on_before_submit=ctx.options.get("on_before_submit"),
        )
        duration_ms = max(0, int((res.finished_at - res.started_at).total_seconds() * 1000))
        safe_details = scrub_scenario_secrets(
            {
                "dataset_id": res.dataset_id,
                "outcome_classification": res.outcome_classification,
                "submission_attempted": res.submission_attempted,
                "account_creation_confirmed": res.account_creation_confirmed,
                "validation_errors": [v.model_dump(mode="json") for v in res.validation_errors],
                "affected_fields": list(res.affected_fields),
                "page_title": res.page_title,
                "redirect_info": res.redirect_info.model_dump(mode="json") if res.redirect_info else None,
                "intervention_required": res.intervention_required,
                "intervention_type": res.intervention_type,
                "console_summary": res.console_summary,
                "network_summary": res.network_summary,
                "request_correlation_ids": list(res.request_correlation_ids),
                "execution_history": list(res.execution_history),
            },
            scenario,
        )
        return CapabilityExecutionResult(
            capability_id=AUTO_SIGNUP_METADATA.capability_id,
            scenario_id=res.scenario_id,
            execution_state=res.execution_state,
            functional_outcome=res.functional_outcome,
            bug_classification=_map_outcome_to_bug_classification(res),
            expected_outcome=scrub_scenario_secrets(res.expected_outcome, scenario),
            actual_outcome=scrub_scenario_secrets(res.actual_outcome, scenario),
            duration_ms=duration_ms,
            final_url=redact_url(res.final_url) if res.final_url else None,
            error_message=scrub_scenario_secrets(res.error_details, scenario) if res.error_details else None,
            evidence_refs=redact_sensitive_data(res.evidence_references),
            details=safe_details,
        )

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]:
        """Summarize Auto Signup capability execution results for reporting."""
        summary = {
            "capability_id": AUTO_SIGNUP_METADATA.capability_id,
            "total_scenarios": len(results),
            "passed": sum(1 for r in results if r.functional_outcome == "PASSED"),
            "passed_with_warnings": sum(1 for r in results if r.functional_outcome == "PASSED_WITH_WARNINGS"),
            "failed": sum(1 for r in results if r.functional_outcome == "FAILED"),
            "inconclusive": sum(1 for r in results if r.functional_outcome == "INCONCLUSIVE"),
            "confirmed_account_creations": sum(
                1 for r in results if (r.details or {}).get("account_creation_confirmed") == "confirmed"
            ),
            "interventions_required": sum(
                1 for r in results if (r.details or {}).get("intervention_required") is True
            ),
            "results": [r.to_redacted_summary() for r in results],
        }
        return summary


def register_auto_signup_capability(
    registry: CapabilityRegistry,
    **kwargs: Any,
) -> CapabilityMetadata:
    """Explicitly instantiate and register AutoSignupCapability in the supplied registry."""
    capability = AutoSignupCapability(**kwargs)
    return registry.register(capability)
