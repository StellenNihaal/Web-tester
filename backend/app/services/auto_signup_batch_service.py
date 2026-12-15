import copy
import hashlib
import inspect
import json
import logging
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.automation.browser_engine import BrowserManager
from app.automation.evidence_collector import EvidenceCollector
from app.database.base import utc_now
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupExecutionResult,
    AutoSignupScenario,
    SignupFormSchema,
    VerifiedDeliveryConfig,
)
from app.security.credential_vault import decrypt_credentials, encrypt_credentials
from app.security.redaction import redact_sensitive_data, redact_url
from app.services.auto_signup_executor import (
    AutoSignupAuthorizationError,
    AutoSignupExecutor,
    scrub_scenario_secrets,
)

logger = logging.getLogger(__name__)

_ALLOWED_TEST_ENVIRONMENTS = frozenset({"staging", "qa", "sandbox"})
_RESERVED_NON_ROUTABLE_EMAIL_DOMAINS = frozenset({"example.test", "test.local", "localhost", "invalid"})


def _is_non_routable_email_sink(email_val: str) -> bool:
    """Return True only for RFC-reserved non-routable sink domains or syntactically unroutable invalid inputs."""
    raw = email_val.strip().lower()
    if "@" not in raw:
        return True
    domain = raw.rsplit("@", 1)[-1].strip(".")
    if not domain or "." not in domain and domain != "localhost":
        return True
    return (
        domain in _RESERVED_NON_ROUTABLE_EMAIL_DOMAINS
        or domain.endswith(".test")
        or domain.endswith(".invalid")
        or domain.endswith(".localhost")
    )


def _normalize_phone_digits(phone_val: str) -> str:
    return "".join(ch for ch in str(phone_val) if ch.isdigit())


def _is_unroutable_invalid_phone(phone_val: str) -> bool:
    """Only allow phone values in non_delivery mode if they are clearly invalid/unroutable (e.g. negative test '<7 digits')."""
    digits = _normalize_phone_digits(phone_val)
    return len(digits) < 7


def _validate_delivery_policy(
    scenario: AutoSignupScenario,
    *,
    delivery_config: VerifiedDeliveryConfig,
) -> None:
    if delivery_config.mode == "explicitly_authorized_delivery":
        if not delivery_config.allow_real_delivery or not (delivery_config.explicit_delivery_authorized_by or "").strip():
            raise AutoSignupAuthorizationError(
                "Explicit delivery mode requires allow_real_delivery=True and explicit_delivery_authorized_by."
            )
        return

    if delivery_config.mode == "verified_test_sink":
        if not delivery_config.sink_verified:
            raise AutoSignupAuthorizationError(
                "Verified test sink mode requires sink_verified=True."
            )

    verified_email_domains = {
        d.lower().strip(".") for d in delivery_config.verified_email_sink_domains if d and d.strip(".")
    }
    verified_sms_digits = {
        _normalize_phone_digits(n) for n in delivery_config.verified_sms_sink_numbers if _normalize_phone_digits(n)
    }

    for fname, fval in scenario.field_values.items():
        if not isinstance(fval, str) or not fval.strip():
            continue
        low = fname.lower()
        if "email" in low:
            if _is_non_routable_email_sink(fval):
                continue
            domain = fval.strip().lower().rsplit("@", 1)[-1].strip(".")
            if delivery_config.mode == "verified_test_sink" and domain in verified_email_domains:
                continue
            raise AutoSignupAuthorizationError(
                f"Scenario '{scenario.scenario_id}' email '{fname}' targets an unverified external domain under '{delivery_config.mode}' policy."
            )
        if any(k in low for k in ("phone", "mobile", "sms", "tel")):
            if _is_unroutable_invalid_phone(fval):
                continue
            digits = _normalize_phone_digits(fval)
            if delivery_config.mode == "verified_test_sink" and digits in verified_sms_digits:
                continue
            raise AutoSignupAuthorizationError(
                f"Scenario '{scenario.scenario_id}' phone '{fname}' is blocked under '{delivery_config.mode}' policy without a verified SMS test sink."
            )


def validate_batch_safety(
    *,
    project: Project,
    target_url: str,
    scenarios: list[AutoSignupScenario],
    approval: AutoSignupBatchApproval,
    user_id: int | None = None,
    is_admin: bool = False,
    allow_local: bool = False,
    require_verified_target: bool = False,
    allow_real_email_sms: bool = False,
    approved_test_email_domains: list[str] | None = None,
    delivery_config: VerifiedDeliveryConfig | None = None,
) -> None:
    """Enforce ownership, environment, approval, target, and verified email/SMS delivery policy."""
    if not scenarios:
        raise AutoSignupAuthorizationError("Auto Signup batch must contain at least one scenario.")

    scenario_ids = [sc.scenario_id for sc in scenarios]
    if len(scenario_ids) != len(set(scenario_ids)):
        raise AutoSignupAuthorizationError("Auto Signup batch contains duplicate scenario IDs.")

    if project.environment_type not in _ALLOWED_TEST_ENVIRONMENTS:
        raise AutoSignupAuthorizationError(
            f"Project environment '{project.environment_type}' is not an authorized test/staging environment."
        )
    if approval.environment_type not in _ALLOWED_TEST_ENVIRONMENTS:
        raise AutoSignupAuthorizationError(
            f"Approval environment '{approval.environment_type}' is not an authorized test/staging environment."
        )
    if require_verified_target and not project.target_verified:
        raise AutoSignupAuthorizationError(
            f"Project {project.id} target is not verified for Auto Signup execution."
        )

    effective_delivery = delivery_config or VerifiedDeliveryConfig(
        mode="non_delivery",
        allow_real_delivery=allow_real_email_sms,
    )
    if allow_real_email_sms and delivery_config is None:
        raise AutoSignupAuthorizationError(
            "allow_real_email_sms=True requires an explicit VerifiedDeliveryConfig with mode='explicitly_authorized_delivery'."
        )
    if approved_test_email_domains and delivery_config is None:
        raise AutoSignupAuthorizationError(
            "External email domains require an explicit VerifiedDeliveryConfig with sink_verified=True."
        )

    for sc in scenarios:
        AutoSignupExecutor.verify_authorization(
            project,
            target_url,
            sc,
            approval,
            allow_local=allow_local,
            requesting_user_id=user_id,
            is_admin=is_admin,
        )
        _validate_delivery_policy(sc, delivery_config=effective_delivery)


class AutoSignupBatchService:
    """Persistent Celery-backed batch orchestration and result persistence for Auto Signup."""

    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _canonicalize_url(url: str) -> str:
        parsed = urlparse(url.strip())
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower().strip(".")
        port = parsed.port
        if (scheme == "http" and port == 80) or (scheme == "https" and port == 443) or not port:
            netloc = host
        else:
            netloc = f"{host}:{port}"
        path = parsed.path or "/"
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        query = urlencode(sorted(parse_qsl(parsed.query, keep_blank_values=True)), doseq=True)
        return urlunparse((scheme, netloc, path, "", query, ""))

    @classmethod
    def compute_idempotency_key(
        cls,
        project_id: int,
        target_url: str,
        batch_id: str,
        scenario_ids: list[str],
        *,
        user_id: int | None = None,
        scenarios: list[AutoSignupScenario] | None = None,
    ) -> str:
        """Compute deterministic SHA-256 idempotency key from canonical non-sensitive execution details."""
        canonical_scenarios = []
        if scenarios:
            for sc in sorted(scenarios, key=lambda item: item.scenario_id):
                red = sc.to_redacted_dict()
                canonical_scenarios.append(
                    {
                        "scenario_id": sc.scenario_id,
                        "category": sc.category,
                        "dataset_id": sc.dataset_id,
                        "outcome_classification": sc.outcome_classification,
                        "field_values": red.get("field_values", {}),
                        "validation_conditions": sorted(sc.validation_conditions),
                    }
                )
        raw = json.dumps(
            {
                "t": "auto_signup",
                "p": project_id,
                "uid": user_id,
                "u": cls._canonicalize_url(target_url),
                "b": batch_id.strip(),
                "s": sorted(scenario_ids),
                "sc": canonical_scenarios,
            },
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:64]

    @staticmethod
    def _has_uncertain_submission(job: BackgroundJob) -> bool:
        ref = job.result_reference if isinstance(job.result_reference, dict) else {}
        checkpoints = ref.get("scenario_checkpoints") if isinstance(ref.get("scenario_checkpoints"), dict) else {}
        for cp in checkpoints.values():
            if not isinstance(cp, dict):
                continue
            if cp.get("recovery_required") is True:
                return True
            if cp.get("state") in ("submission_attempted", "inconclusive_crash_recovery"):
                return True
            if job.status in ("failed", "cancelled") and cp.get("submission_attempted") is True:
                return True
        for res in ref.get("scenario_results") or []:
            if isinstance(res, dict) and res.get("account_creation_confirmed") == "unknown":
                return True
        return False

    @classmethod
    def _resolve_existing_job(cls, existing: BackgroundJob) -> BackgroundJob:
        if cls._has_uncertain_submission(existing):
            raise AutoSignupAuthorizationError(
                f"Existing Auto Signup job {existing.id} has an uncertain or previously attempted submission; automatic retry is blocked pending reconciliation."
            )
        return existing

    def create_and_queue_batch(
        self,
        *,
        project: Project,
        user_id: int,
        target_url: str,
        form: SignupFormSchema,
        scenarios: list[AutoSignupScenario],
        approval: AutoSignupBatchApproval,
        is_admin: bool = False,
        allow_local: bool = False,
        require_verified_target: bool = False,
        allow_real_email_sms: bool = False,
        approved_test_email_domains: list[str] | None = None,
        delivery_config: VerifiedDeliveryConfig | None = None,
        enqueue_fn: Callable[[int], str | None] | None = None,
    ) -> BackgroundJob:
        """Validate batch authorization, persist BackgroundJob/TestRun/TestCase records, and enqueue Celery task."""
        job, _deduplicated = self.create_and_queue_batch_with_status(
            project=project,
            user_id=user_id,
            target_url=target_url,
            form=form,
            scenarios=scenarios,
            approval=approval,
            is_admin=is_admin,
            allow_local=allow_local,
            require_verified_target=require_verified_target,
            allow_real_email_sms=allow_real_email_sms,
            approved_test_email_domains=approved_test_email_domains,
            delivery_config=delivery_config,
            enqueue_fn=enqueue_fn,
        )
        return job

    def create_and_queue_batch_with_status(
        self,
        *,
        project: Project,
        user_id: int,
        target_url: str,
        form: SignupFormSchema,
        scenarios: list[AutoSignupScenario],
        approval: AutoSignupBatchApproval,
        is_admin: bool = False,
        allow_local: bool = False,
        require_verified_target: bool = False,
        allow_real_email_sms: bool = False,
        approved_test_email_domains: list[str] | None = None,
        delivery_config: VerifiedDeliveryConfig | None = None,
        enqueue_fn: Callable[[int], str | None] | None = None,
    ) -> tuple[BackgroundJob, bool]:
        """Like create_and_queue_batch(), returning (job, deduplicated)."""
        effective_delivery = delivery_config or VerifiedDeliveryConfig(
            mode="non_delivery",
            allow_real_delivery=allow_real_email_sms,
        )
        validate_batch_safety(
            project=project,
            target_url=target_url,
            scenarios=scenarios,
            approval=approval,
            user_id=user_id,
            is_admin=is_admin,
            allow_local=allow_local,
            require_verified_target=require_verified_target,
            allow_real_email_sms=allow_real_email_sms,
            approved_test_email_domains=approved_test_email_domains,
            delivery_config=delivery_config,
        )

        from app.workers.jobs_worker import auto_signup_batch_job_task, reconcile_stale_jobs

        reconcile_stale_jobs(self.db, project_id=project.id)
        scenario_ids = [s.scenario_id for s in scenarios]
        idem_key = self.compute_idempotency_key(
            project.id,
            target_url,
            approval.batch_id,
            scenario_ids,
            user_id=user_id,
            scenarios=scenarios,
        )

        existing = (
            self.db.query(BackgroundJob)
            .filter(
                BackgroundJob.project_id == project.id,
                BackgroundJob.auto_signup_idempotency_key == idem_key,
            )
            .order_by(BackgroundJob.id.desc())
            .first()
        )
        if existing is not None:
            return self._resolve_existing_job(existing), True

        test_run = TestRun(
            project_id=project.id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=len(scenarios),
            created_by=user_id,
        )
        self.db.add(test_run)
        self.db.flush()

        scenario_case_ids: dict[str, int] = {}
        for sc in scenarios:
            tc = TestCase(
                project_id=project.id,
                module_type="frontend",
                title=f"[{sc.scenario_id}] {sc.description}"[:255],
                description=sc.description,
                category="auto_signup",
                severity="medium",
                target_identifier=redact_url(target_url)[:512],
                is_destructive=False,
                structured_definition={
                    "auto_signup_batch_id": approval.batch_id,
                    "scenario": sc.to_redacted_dict(),
                },
                expected_result=sc.expected_outcome,
                approval_status="approved",
                approved_by=approval.requested_by_user_id,
                approved_at=approval.approved_at,
                created_by_ai=True,
            )
            self.db.add(tc)
            self.db.flush()
            scenario_case_ids[sc.scenario_id] = tc.id

        encrypted_payload = encrypt_credentials(
            {"scenarios": [s.model_dump(mode="json") for s in scenarios]}
        )

        initial_checkpoints = {
            sc.scenario_id: {"state": "pending", "submission_attempted": False}
            for sc in scenarios
        }
        job = BackgroundJob(
            project_id=project.id,
            user_id=user_id,
            job_type="auto_signup",
            status="queued",
            progress_percent=0,
            current_step="Queued Auto Signup batch",
            idempotency_key=idem_key,
            auto_signup_idempotency_key=idem_key,
            request_payload={
                "batch_id": approval.batch_id,
                "target_url": redact_url(target_url),
                "allow_local": allow_local,
                "require_verified_target": require_verified_target,
                "allow_real_email_sms": allow_real_email_sms,
                "approved_test_email_domains": list(approved_test_email_domains or []),
                "delivery_config": effective_delivery.model_dump(mode="json"),
                "approval": approval.model_dump(mode="json"),
                "form": form.model_dump(mode="json"),
                "scenarios_redacted": [s.to_redacted_dict() for s in scenarios],
                "encrypted_scenarios": encrypted_payload,
                "run_id": test_run.id,
                "scenario_case_ids": scenario_case_ids,
            },
            result_reference={
                "batch_id": approval.batch_id,
                "batch_status": "QUEUED",
                "dispatch_state": "pending_dispatch",
                "run_id": test_run.id,
                "total_scenarios": len(scenarios),
                "completed_scenarios": 0,
                "scenario_checkpoints": initial_checkpoints,
                "scenario_results": [],
            },
        )
        self.db.add(job)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            winner = (
                self.db.query(BackgroundJob)
                .filter(
                    BackgroundJob.project_id == project.id,
                    BackgroundJob.auto_signup_idempotency_key == idem_key,
                )
                .order_by(BackgroundJob.id.desc())
                .first()
            )
            if winner is not None:
                return self._resolve_existing_job(winner), True
            raise
        self.db.refresh(job)

        try:
            if enqueue_fn is not None:
                task_id = enqueue_fn(job.id)
            else:
                async_res = auto_signup_batch_job_task.delay(job.id)
                task_id = str(async_res.id) if async_res and getattr(async_res, "id", None) else None
        except Exception as exc:
            now_fail = utc_now()
            safe_err = str(redact_sensitive_data(str(exc)))
            fail_ref = copy.deepcopy(job.result_reference or {})
            fail_ref["batch_status"] = "FAILED"
            fail_ref["dispatch_state"] = "dispatch_failed"
            fail_ref["dispatch_error"] = safe_err
            job.status = "failed"
            job.current_step = "Celery enqueue failed"
            job.error_details = f"Failed to enqueue Auto Signup task: {safe_err}"
            job.completed_at = now_fail
            job.result_reference = fail_ref
            flag_modified(job, "result_reference")
            test_run.status = "failed"
            test_run.finished_at = now_fail
            self.db.commit()
            raise RuntimeError(f"Auto Signup task enqueue failed: {safe_err}") from exc

        disp_ref = copy.deepcopy(job.result_reference or {})
        disp_ref["dispatch_state"] = "dispatched"
        job.result_reference = disp_ref
        flag_modified(job, "result_reference")
        if task_id:
            job.celery_task_id = task_id
            test_run.celery_task_id = task_id
        self.db.commit()
        self.db.refresh(job)
        return job, False

    def execute_batch_job(
        self,
        job_id: int,
        *,
        executor_factory: Callable[[EvidenceCollector], AutoSignupExecutor] | None = None,
        browser_manager: BrowserManager | None = None,
    ) -> dict[str, Any]:
        """Execute a queued Auto Signup batch job scenario-by-scenario with checkpoint recovery."""
        from app.workers.jobs_worker import _JobHeartbeat, _is_job_cancelled

        job = self.db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        if job is None or job.status in ("completed", "cancelled", "failed"):
            return {"job_id": job_id, "skipped": True}

        payload = dict(job.request_payload or {})
        project = self.db.query(Project).filter(Project.id == job.project_id).first()
        test_run = self.db.query(TestRun).filter(TestRun.id == payload.get("run_id")).first()
        if project is None or test_run is None:
            raise ValueError(f"Missing project or TestRun for Auto Signup job {job_id}.")

        approval = AutoSignupBatchApproval.model_validate(payload["approval"])
        form = SignupFormSchema.model_validate(payload["form"])
        decrypted = decrypt_credentials(payload["encrypted_scenarios"])
        scenarios = [AutoSignupScenario.model_validate(item) for item in decrypted.get("scenarios", [])]
        target_url = str(payload["target_url"])
        allow_local = bool(payload.get("allow_local", False))
        require_verified_target = bool(payload.get("require_verified_target", False))
        allow_real_email_sms = bool(payload.get("allow_real_email_sms", False))
        approved_domains = list(payload.get("approved_test_email_domains") or [])
        delivery_cfg = (
            VerifiedDeliveryConfig.model_validate(payload["delivery_config"])
            if payload.get("delivery_config")
            else VerifiedDeliveryConfig(mode="non_delivery")
        )
        scenario_case_ids: dict[str, int] = dict(payload.get("scenario_case_ids") or {})

        ref = copy.deepcopy(job.result_reference or {})
        checkpoints: dict[str, Any] = dict(ref.get("scenario_checkpoints") or {})
        persisted_results: list[dict[str, Any]] = list(ref.get("scenario_results") or [])

        now = utc_now()
        job.status = "running"
        job.started_at = job.started_at or now
        job.progress_percent = max(job.progress_percent, 5)
        job.current_step = "Starting Auto Signup batch"
        ref["batch_status"] = "RUNNING"
        job.result_reference = ref
        test_run.status = "running"
        test_run.started_at = test_run.started_at or now
        self.db.commit()

        evidence_collector = EvidenceCollector(self.db)
        owns_browser = browser_manager is None and executor_factory is None
        bm = browser_manager
        if owns_browser:
            bm = BrowserManager(browser_type="chromium", headless=True)
            bm.start()

        executor = (
            executor_factory(evidence_collector)
            if executor_factory is not None
            else AutoSignupExecutor(browser_manager=bm, evidence_collector=evidence_collector)
        )

        total = max(1, len(scenarios))
        cancelled_early = False

        try:
            with _JobHeartbeat(job_id):
                for idx, sc in enumerate(scenarios, start=1):
                    if _is_job_cancelled(job_id):
                        cancelled_early = True
                        break

                    cp = checkpoints.get(sc.scenario_id) or {}
                    cp_state = cp.get("state")
                    tc_id = scenario_case_ids.get(sc.scenario_id)
                    existing_result = (
                        self.db.query(TestResult)
                        .filter(TestResult.test_run_id == test_run.id, TestResult.test_case_id == tc_id)
                        .first()
                        if tc_id is not None
                        else None
                    )

                    if cp_state == "completed":
                        continue

                    if cp_state in ("submission_attempted", "inconclusive_crash_recovery"):
                        # Crash recovery: never automatically resubmit a previously attempted signup!
                        checkpoints[sc.scenario_id] = {
                            "state": "inconclusive_crash_recovery",
                            "submission_attempted": True,
                            "recovery_required": True,
                            "updated_at": utc_now().isoformat(),
                        }
                        rec_summary = {
                            "scenario_id": sc.scenario_id,
                            "dataset_id": sc.dataset_id,
                            "execution_state": "EXECUTION_ERROR",
                            "functional_outcome": "INCONCLUSIVE",
                            "outcome_classification": "INCONCLUSIVE",
                            "expected_outcome": sc.expected_outcome,
                            "actual_outcome": "Worker restarted after submission attempt; automatic resubmission blocked pending reconciliation.",
                            "submission_attempted": True,
                            "account_creation_confirmed": "unknown",
                            "recovery_required": True,
                        }
                        if not any(r.get("scenario_id") == sc.scenario_id for r in persisted_results):
                            persisted_results.append(rec_summary)
                        target_row = existing_result or self._create_placeholder_result(test_run=test_run, test_case_id=tc_id)
                        self._update_result_row(
                            result_row=target_row,
                            scenario=sc,
                            approval=approval,
                            summary=rec_summary,
                            status="error",
                            exec_res=None,
                        )
                        self._commit_progress(job, ref, checkpoints, persisted_results, idx, total, f"Recovered {sc.scenario_id} as INCONCLUSIVE")
                        continue

                    if cp_state == "execution_started":
                        # Worker crashed before final submit action; mark error without repeating
                        checkpoints[sc.scenario_id] = {
                            "state": "execution_failed_before_submit",
                            "submission_attempted": False,
                            "updated_at": utc_now().isoformat(),
                        }
                        pre_summary = {
                            "scenario_id": sc.scenario_id,
                            "dataset_id": sc.dataset_id,
                            "execution_state": "EXECUTION_ERROR",
                            "functional_outcome": "INCONCLUSIVE",
                            "outcome_classification": "INCONCLUSIVE",
                            "expected_outcome": sc.expected_outcome,
                            "actual_outcome": "Worker interrupted before form submission; scenario marked incomplete.",
                            "submission_attempted": False,
                            "account_creation_confirmed": "not_confirmed",
                        }
                        if not any(r.get("scenario_id") == sc.scenario_id for r in persisted_results):
                            persisted_results.append(pre_summary)
                        target_row = existing_result or self._create_placeholder_result(test_run=test_run, test_case_id=tc_id)
                        self._update_result_row(
                            result_row=target_row,
                            scenario=sc,
                            approval=approval,
                            summary=pre_summary,
                            status="error",
                            exec_res=None,
                        )
                        self._commit_progress(job, ref, checkpoints, persisted_results, idx, total, f"Recovered pre-submit {sc.scenario_id}")
                        continue

                    # Pre-submission safety revalidation before every scenario
                    try:
                        validate_batch_safety(
                            project=project,
                            target_url=target_url,
                            scenarios=[sc],
                            approval=approval,
                            user_id=job.user_id,
                            allow_local=allow_local,
                            require_verified_target=require_verified_target,
                            allow_real_email_sms=allow_real_email_sms,
                            approved_test_email_domains=approved_domains,
                            delivery_config=delivery_cfg,
                        )
                    except AutoSignupAuthorizationError as auth_exc:
                        safe_err = str(redact_sensitive_data(str(auth_exc)))
                        checkpoints[sc.scenario_id] = {
                            "state": "completed",
                            "submission_attempted": False,
                            "outcome": "INCONCLUSIVE",
                            "updated_at": utc_now().isoformat(),
                        }
                        err_summary = {
                            "scenario_id": sc.scenario_id,
                            "dataset_id": sc.dataset_id,
                            "execution_state": "EXECUTION_ERROR",
                            "functional_outcome": "INCONCLUSIVE",
                            "outcome_classification": "INCONCLUSIVE",
                            "expected_outcome": sc.expected_outcome,
                            "actual_outcome": f"Pre-submission safety check rejected scenario: {safe_err}",
                            "submission_attempted": False,
                            "account_creation_confirmed": "not_confirmed",
                            "error_details": safe_err,
                        }
                        persisted_results.append(err_summary)
                        self._persist_test_result(
                            test_run=test_run,
                            test_case_id=tc_id,
                            scenario=sc,
                            approval=approval,
                            summary=err_summary,
                            status="error",
                        )
                        self._commit_progress(job, ref, checkpoints, persisted_results, idx, total, f"Rejected {sc.scenario_id} before submission")
                        continue

                    # Persist execution_started checkpoint BEFORE launching/running scenario
                    checkpoints[sc.scenario_id] = {
                        "state": "execution_started",
                        "submission_attempted": False,
                        "started_at": utc_now().isoformat(),
                    }
                    self._commit_progress(
                        job,
                        ref,
                        checkpoints,
                        persisted_results,
                        max(0, idx - 1),
                        total,
                        f"Executing scenario {idx}/{total}: {sc.scenario_id}",
                    )

                    result_row = existing_result or self._create_placeholder_result(test_run=test_run, test_case_id=tc_id)

                    def _mark_before_submit(sid: str = sc.scenario_id) -> None:
                        checkpoints[sid] = {
                            "state": "submission_attempted",
                            "submission_attempted": True,
                            "submit_started_at": utc_now().isoformat(),
                        }
                        self._commit_progress(
                            job,
                            ref,
                            checkpoints,
                            persisted_results,
                            max(0, idx - 1),
                            total,
                            f"Submitting scenario {idx}/{total}: {sid}",
                        )

                    try:
                        exec_kwargs: dict[str, Any] = {
                            "project": project,
                            "target_url": target_url,
                            "form": form,
                            "scenario": sc,
                            "approval": approval,
                            "allow_local": allow_local,
                            "test_result": result_row,
                        }
                        if "on_before_submit" in inspect.signature(executor.execute_scenario).parameters:
                            exec_kwargs["on_before_submit"] = _mark_before_submit
                        res: AutoSignupExecutionResult = executor.execute_scenario(**exec_kwargs)
                        if res.outcome_classification == "BLOCKED_REQUIRES_INTERVENTION":
                            db_status = "skipped"
                        elif res.functional_outcome == "PASSED":
                            db_status = "passed"
                        elif res.functional_outcome == "INCONCLUSIVE":
                            db_status = "error"
                        else:
                            db_status = "failed"

                        summary = scrub_scenario_secrets(res.model_dump(mode="json"), sc)
                        checkpoints[sc.scenario_id] = {
                            "state": "completed",
                            "submission_attempted": res.submission_attempted,
                            "outcome_classification": res.outcome_classification,
                            "functional_outcome": res.functional_outcome,
                            "updated_at": utc_now().isoformat(),
                        }
                        persisted_results.append(summary)
                        self._update_result_row(
                            result_row=result_row,
                            scenario=sc,
                            approval=approval,
                            summary=summary,
                            status=db_status,
                            exec_res=res,
                        )
                    except Exception as exc:
                        safe_err = str(scrub_scenario_secrets(str(exc), sc))
                        was_submitted = bool((checkpoints.get(sc.scenario_id) or {}).get("submission_attempted", False))
                        checkpoints[sc.scenario_id] = {
                            "state": "inconclusive_crash_recovery" if was_submitted else "completed",
                            "submission_attempted": was_submitted,
                            "recovery_required": was_submitted,
                            "outcome_classification": "INCONCLUSIVE",
                            "functional_outcome": "INCONCLUSIVE",
                            "updated_at": utc_now().isoformat(),
                        }
                        err_summary = {
                            "scenario_id": sc.scenario_id,
                            "dataset_id": sc.dataset_id,
                            "execution_state": "EXECUTION_ERROR",
                            "functional_outcome": "INCONCLUSIVE",
                            "outcome_classification": "INCONCLUSIVE",
                            "expected_outcome": sc.expected_outcome,
                            "actual_outcome": f"Scenario execution failed: {safe_err}",
                            "submission_attempted": was_submitted,
                            "account_creation_confirmed": "unknown" if was_submitted else "not_confirmed",
                            "error_details": safe_err,
                        }
                        persisted_results.append(err_summary)
                        self._update_result_row(
                            result_row=result_row,
                            scenario=sc,
                            approval=approval,
                            summary=err_summary,
                            status="error",
                            exec_res=None,
                        )

                    self._commit_progress(
                        job,
                        ref,
                        checkpoints,
                        persisted_results,
                        idx,
                        total,
                        f"Completed scenario {idx}/{total}: {sc.scenario_id}",
                    )
        finally:
            if owns_browser and bm is not None:
                bm.close()

        # Reconstruct all counters from persisted TestResult rows for redelivery consistency
        persisted_rows = self.db.query(TestResult).filter(TestResult.test_run_id == test_run.id).all()
        passed_cnt = sum(1 for r in persisted_rows if r.status == "passed")
        failed_cnt = sum(1 for r in persisted_rows if r.status == "failed")
        error_cnt = sum(1 for r in persisted_rows if r.status == "error")
        blocked_cnt = sum(1 for r in persisted_rows if r.status == "skipped")

        finished_at = utc_now()
        test_run.passed_tests = passed_cnt
        test_run.failed_tests = failed_cnt
        test_run.error_tests = error_cnt
        test_run.finished_at = finished_at

        if cancelled_early or _is_job_cancelled(job_id):
            batch_status = "CANCELLED"
            job.status = "cancelled"
            job.current_step = "Cancelled between scenarios"
            test_run.status = "cancelled"
        elif blocked_cnt == len(scenarios):
            batch_status = "BLOCKED"
            job.status = "completed"
            job.progress_percent = 100
            job.current_step = "Blocked awaiting CAPTCHA/OTP intervention"
            test_run.status = "completed"
        elif passed_cnt == len(scenarios):
            batch_status = "COMPLETED"
            job.status = "completed"
            job.progress_percent = 100
            job.current_step = "Auto Signup batch completed"
            test_run.status = "completed"
        elif passed_cnt > 0 or blocked_cnt > 0:
            batch_status = "PARTIALLY_COMPLETED"
            job.status = "completed"
            job.progress_percent = 100
            job.current_step = "Auto Signup batch partially completed"
            test_run.status = "completed"
        else:
            batch_status = "FAILED"
            job.status = "failed"
            job.current_step = "Auto Signup batch failed"
            job.error_details = "All Auto Signup scenarios failed or errored."
            test_run.status = "failed"

        ref["batch_status"] = batch_status
        ref["completed_scenarios"] = len(persisted_results)
        ref["scenario_checkpoints"] = checkpoints
        ref["scenario_results"] = persisted_results
        job.result_reference = copy.deepcopy(ref)
        flag_modified(job, "result_reference")
        job.completed_at = finished_at
        self.db.commit()

        return {
            "job_id": job.id,
            "run_id": test_run.id,
            "batch_status": batch_status,
            "completed_scenarios": len(persisted_results),
        }

    def _commit_progress(
        self,
        job: BackgroundJob,
        ref: dict[str, Any],
        checkpoints: dict[str, Any],
        persisted_results: list[dict[str, Any]],
        completed_count: int,
        total: int,
        step: str,
    ) -> None:
        pct = min(95, max(5, int((completed_count / max(1, total)) * 90) + 5))
        ref["completed_scenarios"] = len(persisted_results)
        ref["scenario_checkpoints"] = checkpoints
        ref["scenario_results"] = persisted_results
        job.result_reference = copy.deepcopy(ref)
        flag_modified(job, "result_reference")
        job.progress_percent = max(job.progress_percent, pct)
        job.current_step = step[:255]
        job.updated_at = utc_now()
        self.db.commit()

    def _create_placeholder_result(self, *, test_run: TestRun, test_case_id: int | None) -> TestResult:
        row = TestResult(
            test_run_id=test_run.id,
            test_case_id=test_case_id,
            status="skipped",
            actual_result="Pending",
        )
        self.db.add(row)
        self.db.flush()
        return row

    def _persist_test_result(
        self,
        *,
        test_run: TestRun,
        test_case_id: int | None,
        scenario: AutoSignupScenario,
        approval: AutoSignupBatchApproval,
        summary: dict[str, Any],
        status: str,
    ) -> TestResult:
        row = self._create_placeholder_result(test_run=test_run, test_case_id=test_case_id)
        self._update_result_row(
            result_row=row,
            scenario=scenario,
            approval=approval,
            summary=summary,
            status=status,
            exec_res=None,
        )
        return row

    @staticmethod
    def _update_result_row(
        *,
        result_row: TestResult,
        scenario: AutoSignupScenario,
        approval: AutoSignupBatchApproval,
        summary: dict[str, Any],
        status: str,
        exec_res: AutoSignupExecutionResult | None,
    ) -> None:
        scrubbed_summary = scrub_scenario_secrets(summary, scenario)
        result_row.status = status
        result_row.actual_result = str(scrub_scenario_secrets(scrubbed_summary.get("actual_outcome") or "", scenario))
        err = scrubbed_summary.get("error_details")
        result_row.error_description = str(scrub_scenario_secrets(err, scenario)) if err else None
        if exec_res is not None:
            delta_ms = int((exec_res.finished_at - exec_res.started_at).total_seconds() * 1000)
            result_row.duration_ms = max(0, delta_ms)
            result_row.console_errors = scrub_scenario_secrets(exec_res.console_summary.get("errors"), scenario)
            result_row.network_errors = scrub_scenario_secrets(exec_res.network_summary.get("network_errors"), scenario)
        result_row.redacted_request = {
            "batch_id": approval.batch_id,
            "scenario_id": scenario.scenario_id,
            "dataset_id": scenario.dataset_id,
            "target_domain": approval.target_domain,
            "authorized_tenant_subdomains": list(approval.authorized_tenant_subdomains),
            "field_values": scenario.to_redacted_dict()["field_values"],
        }
        result_row.response_snapshot = {
            "batch_id": approval.batch_id,
            "approval_approved_at": approval.approved_at.isoformat(),
            "approved_scenario_ids": list(approval.approved_scenario_ids),
            "auto_signup_result": scrubbed_summary,
        }
