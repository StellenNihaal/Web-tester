import hashlib
import json
import logging
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupScenario,
    SignupFormSchema,
    VerifiedDeliveryConfig,
)
from app.security.access_control import verify_project_access
from app.security.execution_policy import (
    ExecutionPolicyError,
    enforce_test_execution_policy,
    enforce_verified_target,
)
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import validate_target_url
from app.services.auto_signup_batch_service import AutoSignupBatchService
from app.testing_library.orchestrator import CapabilityPlanItem, UnifiedTestPlan
from app.testing_library.persistence_bridge import redact_functional_case_fields
from app.testing_library.registry import CapabilityRegistry
from app.testing_library.scenario_model import FunctionalTestCase

logger = logging.getLogger(__name__)


class CapabilityExecutionDispatchRequest(BaseModel):
    """Request to dispatch approved UnifiedTestPlan items into persistent Celery background jobs."""

    project_id: int = Field(..., ge=1)
    user_id: int = Field(..., ge=1)
    plan: UnifiedTestPlan
    approved_test_case_db_ids: list[int] = Field(default_factory=list)
    auto_signup_approval: Optional[AutoSignupBatchApproval] = None
    auto_signup_form: Optional[SignupFormSchema] = None
    auto_signup_scenarios: list[AutoSignupScenario] = Field(default_factory=list)
    auto_signup_delivery_config: Optional[VerifiedDeliveryConfig] = None
    auth_profile_id: Optional[int] = Field(default=None, ge=1)
    browser: Literal["chromium", "firefox", "webkit"] = "chromium"
    viewport_width: int = Field(default=1920, ge=320, le=3840)
    viewport_height: int = Field(default=1080, ge=240, le=2160)
    confirm_destructive: bool = False
    allow_local: bool = False
    require_verified_target: bool = False
    is_admin: bool = False


class CapabilityDispatchedJob(BaseModel):
    """Metadata for a persisted BackgroundJob dispatched for a capability."""

    capability_id: str
    job_id: int
    job_type: Literal["frontend_execution", "backend_execution", "auto_signup"]
    run_id: Optional[int] = None
    status: str
    deduplicated: bool = False


class CapabilityExecutionDispatchResult(BaseModel):
    """Result of dispatching a UnifiedTestPlan into background jobs."""

    plan_id: str
    project_id: int
    dispatched_jobs: list[CapabilityDispatchedJob] = Field(default_factory=list)
    blocked_capabilities: dict[str, str] = Field(default_factory=dict)
    skipped_capabilities: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


def _is_mixed_combined_case(tc: FunctionalTestCase) -> bool:
    scopes = {st.scope for st in tc.steps}
    return tc.execution_scope == "combined" or ("frontend" in scopes and "backend" in scopes)


def _compute_capability_idempotency_key(
    *,
    job_type: str,
    project_id: int,
    capability_id: str,
    plan_id: str,
    test_case_ids: list[int],
    browser: str,
    auth_profile_id: int | None,
) -> str:
    raw = json.dumps(
        {
            "t": job_type,
            "p": project_id,
            "c": capability_id,
            "plan": plan_id,
            "cases": sorted(test_case_ids),
            "browser": browser,
            "auth": auth_profile_id,
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:64]


class CapabilityExecutionDispatcher:
    """Validates approvals/policies and dispatches capability plans onto existing BackgroundJob + Celery infra."""

    def __init__(
        self,
        db: Session,
        registry: CapabilityRegistry,
        *,
        enqueue_plan_fn: Callable[[int], str | None] | None = None,
        auto_signup_batch_factory: Callable[[Session], AutoSignupBatchService] | None = None,
    ) -> None:
        self.db = db
        self.registry = registry
        self._enqueue_plan_fn = enqueue_plan_fn
        self._auto_signup_batch_factory = auto_signup_batch_factory

    def _dispatch_auto_signup(
        self,
        *,
        project: Project,
        user: User,
        req: CapabilityExecutionDispatchRequest,
        item: CapabilityPlanItem,
    ) -> CapabilityDispatchedJob:
        if req.auto_signup_approval is None or req.auto_signup_form is None:
            raise ExecutionPolicyError(
                "Auto Signup execution requires explicit auto_signup_approval and auto_signup_form."
            )
        scenarios = req.auto_signup_scenarios or [
            AutoSignupScenario.model_validate(s) for s in item.raw_scenarios
        ]
        batch_svc = (
            self._auto_signup_batch_factory(self.db)
            if self._auto_signup_batch_factory is not None
            else AutoSignupBatchService(self.db)
        )
        if callable(getattr(type(batch_svc), "create_and_queue_batch_with_status", None)):
            job, deduplicated = batch_svc.create_and_queue_batch_with_status(
                project=project,
                user_id=user.id,
                target_url=req.plan.target_url,
                form=req.auto_signup_form,
                scenarios=scenarios,
                approval=req.auto_signup_approval,
                is_admin=req.is_admin,
                allow_local=req.allow_local,
                require_verified_target=req.require_verified_target,
                delivery_config=req.auto_signup_delivery_config,
                enqueue_fn=self._enqueue_plan_fn,
            )
        else:
            job = batch_svc.create_and_queue_batch(
                project=project,
                user_id=user.id,
                target_url=req.plan.target_url,
                form=req.auto_signup_form,
                scenarios=scenarios,
                approval=req.auto_signup_approval,
                is_admin=req.is_admin,
                allow_local=req.allow_local,
                require_verified_target=req.require_verified_target,
                delivery_config=req.auto_signup_delivery_config,
                enqueue_fn=self._enqueue_plan_fn,
            )
            deduplicated = False
        ref = job.result_reference if isinstance(job.result_reference, dict) else {}
        return CapabilityDispatchedJob(
            capability_id="auto_signup",
            job_id=job.id,
            job_type="auto_signup",
            run_id=ref.get("run_id"),
            status=job.status,
            deduplicated=deduplicated,
        )

    def dispatch(
        self,
        req: CapabilityExecutionDispatchRequest,
    ) -> CapabilityExecutionDispatchResult:
        """Authorize, enforce approvals/policies, and enqueue background jobs for a UnifiedTestPlan."""
        if req.plan.project_id != req.project_id:
            raise ExecutionPolicyError(
                f"Plan project_id ({req.plan.project_id}) does not match request project_id ({req.project_id})."
            )

        project = self.db.query(Project).filter(Project.id == req.project_id).first()
        if project is None:
            raise ValueError(f"Project {req.project_id} not found.")
        user = self.db.query(User).filter(User.id == req.user_id).first()
        if user is None:
            raise ValueError(f"User {req.user_id} not found.")

        verify_project_access(project, user)
        validate_target_url(
            req.plan.target_url,
            allowed_domains=project.allowed_domains,
            allow_local=req.allow_local,
        )
        enforce_verified_target(
            project,
            target_url=req.plan.target_url,
            require_verified_target=req.require_verified_target,
            db=self.db,
            expected_project_id=project.id,
        )

        from app.workers.jobs_worker import reconcile_stale_jobs, run_capability_plan_job_task

        reconcile_stale_jobs(self.db, project_id=project.id)

        dispatched: list[CapabilityDispatchedJob] = []
        blocked: dict[str, str] = {}
        skipped: dict[str, str] = {}
        warnings: list[str] = []

        for item in req.plan.capability_items:
            cid = item.capability_id
            if item.error:
                skipped[cid] = f"Capability failed during planning: {item.error}"
                continue
            if not item.functional_cases and not item.raw_scenarios:
                skipped[cid] = "No valid scenarios to execute."
                continue

            if cid == "auto_signup":
                dispatched.append(
                    self._dispatch_auto_signup(
                        project=project,
                        user=user,
                        req=req,
                        item=item,
                    )
                )
                continue

            if not self.registry.is_registered(cid):
                skipped[cid] = f"Capability '{cid}' is not registered."
                continue

            # Guard against unsupported mixed UI+API single-case workflows
            mixed_ids = [tc.test_case_id for tc in item.functional_cases if _is_mixed_combined_case(tc)]
            if mixed_ids:
                blocked[cid] = (
                    f"Combined frontend/backend workflow(s) {mixed_ids} cannot be safely executed "
                    "across separate FrontendExecutor and ApiExecutor engines without shared state."
                )
                continue

            # Resolve authoritative TestCase records from MySQL and enforce approval/policy
            db_case_ids = sorted(
                {
                    int(s["test_case_db_id"])
                    for s in item.raw_scenarios
                    if isinstance(s, dict) and s.get("test_case_db_id")
                }
                | set(req.approved_test_case_db_ids)
            )
            if not db_case_ids:
                raise ExecutionPolicyError(
                    f"Capability '{cid}' requires persisted, server-approved TestCase IDs for execution."
                )

            test_cases = (
                self.db.query(TestCase)
                .filter(
                    TestCase.project_id == project.id,
                    TestCase.id.in_(db_case_ids),
                )
                .order_by(TestCase.id.asc())
                .all()
            )
            if len(test_cases) != len(db_case_ids):
                found_ids = {tc.id for tc in test_cases}
                missing = sorted(set(db_case_ids) - found_ids)
                raise ExecutionPolicyError(
                    f"TestCase ID(s) {missing} do not exist or do not belong to project {project.id}."
                )

            enforce_test_execution_policy(
                project,
                test_cases,
                confirm_destructive=req.confirm_destructive,
            )

            # Determine authoritative execution engine without altering DB enums
            is_backend = item.module_type == "backend" or all(tc.module_type == "backend" for tc in test_cases)
            run_module_type: Literal["frontend", "backend"] = "backend" if is_backend else "frontend"
            job_type: Literal["frontend_execution", "backend_execution"] = (
                "backend_execution" if is_backend else "frontend_execution"
            )

            if item.module_type == "combined" and any(tc.module_type != run_module_type for tc in test_cases):
                blocked[cid] = (
                    "Mixed frontend and backend TestCase records in one capability batch cannot share a single TestRun."
                )
                continue

            idem_key = _compute_capability_idempotency_key(
                job_type=job_type,
                project_id=project.id,
                capability_id=cid,
                plan_id=req.plan.plan_id,
                test_case_ids=[tc.id for tc in test_cases],
                browser=req.browser,
                auth_profile_id=req.auth_profile_id,
            )

            existing = (
                self.db.query(BackgroundJob)
                .filter(
                    BackgroundJob.project_id == project.id,
                    BackgroundJob.idempotency_key == idem_key,
                    BackgroundJob.status.in_(["queued", "running"]),
                )
                .order_by(BackgroundJob.id.desc())
                .first()
            )
            if existing is not None:
                ex_ref = existing.result_reference if isinstance(existing.result_reference, dict) else {}
                dispatched.append(
                    CapabilityDispatchedJob(
                        capability_id=cid,
                        job_id=existing.id,
                        job_type=job_type,
                        run_id=ex_ref.get("run_id"),
                        status=existing.status,
                        deduplicated=True,
                    )
                )
                continue

            test_run = TestRun(
                project_id=project.id,
                module_type=run_module_type,
                auth_profile_id=req.auth_profile_id,
                browser=req.browser if run_module_type == "frontend" else None,
                viewport_width=req.viewport_width if run_module_type == "frontend" else None,
                viewport_height=req.viewport_height if run_module_type == "frontend" else None,
                status="queued",
                total_tests=len(test_cases),
                created_by=user.id,
            )
            self.db.add(test_run)
            self.db.flush()

            job = BackgroundJob(
                project_id=project.id,
                user_id=user.id,
                job_type=job_type,
                status="queued",
                progress_percent=0,
                current_step=f"Queued {cid}",
                idempotency_key=idem_key,
                request_payload={
                    **redact_sensitive_data(
                        {
                            "capability_id": cid,
                            "plan_id": req.plan.plan_id,
                            "run_id": test_run.id,
                            "target_url": redact_url(req.plan.target_url),
                            "test_case_ids": [tc.id for tc in test_cases],
                            "functional_case_ids": [fc.test_case_id for fc in item.functional_cases],
                            "auth_profile_id": req.auth_profile_id,
                            "confirm_destructive": req.confirm_destructive,
                            "allow_local": req.allow_local,
                            "require_verified_target": req.require_verified_target,
                            "rag_attribution": list(item.rag_attribution),
                        }
                    ),
                    "functional_cases": [
                        redact_functional_case_fields(fc).model_dump(mode="json")
                        for fc in item.functional_cases
                    ],
                },
                result_reference={
                    "capability_id": cid,
                    "plan_id": req.plan.plan_id,
                    "run_id": test_run.id,
                },
            )
            self.db.add(job)
            self.db.commit()
            self.db.refresh(job)

            try:
                if self._enqueue_plan_fn is not None:
                    task_id = self._enqueue_plan_fn(job.id)
                else:
                    async_res = run_capability_plan_job_task.delay(job.id)
                    task_id = str(async_res.id) if async_res and getattr(async_res, "id", None) else None
                if task_id:
                    job.celery_task_id = task_id
                    test_run.celery_task_id = task_id
                    self.db.commit()
                    self.db.refresh(job)
            except Exception as exc:
                from app.database.base import utc_now

                safe_err = str(redact_sensitive_data(str(exc)))
                now_fail = utc_now()
                job.status = "failed"
                job.current_step = "Celery enqueue failed"
                job.error_details = f"Failed to enqueue capability job: {safe_err}"
                job.completed_at = now_fail
                test_run.status = "failed"
                test_run.finished_at = now_fail
                self.db.commit()
                raise RuntimeError(f"Capability job enqueue failed for '{cid}': {safe_err}") from exc

            dispatched.append(
                CapabilityDispatchedJob(
                    capability_id=cid,
                    job_id=job.id,
                    job_type=job_type,
                    run_id=test_run.id,
                    status=job.status,
                    deduplicated=False,
                )
            )

        return CapabilityExecutionDispatchResult(
            plan_id=req.plan.plan_id,
            project_id=project.id,
            dispatched_jobs=dispatched,
            blocked_capabilities=blocked,
            skipped_capabilities=skipped,
            warnings=warnings,
        )
