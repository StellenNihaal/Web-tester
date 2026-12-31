from typing import Any

from sqlalchemy.orm import Session

from app.automation.api_scenario import ApiScenarioError, compile_api_scenario
from app.automation.playwright_script import ScriptError, plain_steps, read_script, write_script
from app.database.base import utc_now
from app.models.reporting import AuditLog
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.test_generation import BackendAssertion, BackendRequestSpec, FrontendActionStep
from app.schemas.test_review import TestCaseUpdate
from app.services.test_validator import TestValidationError, _scan_for_code_injection


def _get_default_reviewer_id(db: Session) -> int | None:
    user = db.query(User).order_by(User.id.asc()).first()
    return user.id if user else None


def _validate_structured_definition(module_type: str, definition: dict[str, Any]) -> None:
    """Ensure edited structured_definition contains no code injection and valid steps/request."""
    _scan_for_code_injection(definition)
    if module_type == "frontend":
        steps = definition.get("steps")
        if not isinstance(steps, list) or not steps:
            raise TestValidationError("Frontend test case must include a non-empty 'steps' list.")
        for step in steps:
            FrontendActionStep.model_validate(step)
    elif module_type == "backend":
        req = definition.get("request")
        assertions = definition.get("assertions")
        if not req and (definition.get("steps") or definition.get("functional_scenario")):
            # Several ordered calls, or a row saved before `request` was written: every call is checked.
            try:
                scenario = compile_api_scenario(definition)
            except ApiScenarioError as exc:
                raise TestValidationError(f"Backend test case cannot be executed as written: {exc}") from exc
            if not scenario.calls[-1].assertions.get("expected_status_codes"):
                raise TestValidationError("Backend test case must state the expected HTTP status of its last request.")
            for call in scenario.calls:
                BackendRequestSpec.model_validate(call.request)
            return
        if not isinstance(req, dict) or not isinstance(assertions, dict):
            raise TestValidationError("Backend test case must include 'request' and 'assertions'.")
        BackendRequestSpec.model_validate(req)
        BackendAssertion.model_validate(assertions)


def _with_matching_script(title: str, old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Script and steps always say the same: whichever was changed decides, and the other follows."""
    if not new.get("steps") or new.get("functional_scenario"):
        return {k: v for k, v in new.items() if k not in ("script", "script_by")}
    shown = old.get("script") or write_script(title, old.get("steps"))
    if new.get("script") and new["script"] != shown:
        try:
            return {**new, "steps": read_script(str(new["script"])), "script_by": "user"}
        except ScriptError as exc:
            raise TestValidationError(f"The script cannot be used. {exc}") from exc
    if old.get("script") and plain_steps(new["steps"]) == plain_steps(old.get("steps")):
        return {**new, "script": old["script"], "script_by": old.get("script_by", "app")}
    script = write_script(title, new["steps"])
    rest = {k: v for k, v in new.items() if k not in ("script", "script_by")}
    return {**rest, "script": script, "script_by": "app"} if script else rest


def _record_audit(
    db: Session,
    *,
    user_id: int | None,
    project_id: int,
    action: str,
    entity_id: int,
    metadata: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user_id,
            project_id=project_id,
            action=action,
            entity_type="test_case",
            entity_id=entity_id,
            metadata_json=metadata,
        )
    )


class TestReviewService:
    """Manages test case review, editing, version-based approvals, and execution gating."""

    def __init__(self, db: Session, user_id: int | None = None) -> None:
        self.db = db
        self.user_id = user_id  # who changes or approves tests

    def _reviewer_id(self) -> int | None:
        return self.user_id if self.user_id is not None else _get_default_reviewer_id(self.db)

    def list_test_cases(
        self,
        project_id: int,
        *,
        module_type: str | None = None,
        approval_status: str | None = None,
        severity: str | None = None,
    ) -> list[TestCase]:
        query = self.db.query(TestCase).filter(TestCase.project_id == project_id)
        if module_type:
            query = query.filter(TestCase.module_type == module_type.lower())
        if approval_status:
            query = query.filter(TestCase.approval_status == approval_status.lower())
        if severity:
            query = query.filter(TestCase.severity == severity.lower())
        return query.order_by(TestCase.id.asc()).all()

    def update_test_case(self, test_case: TestCase, payload: TestCaseUpdate) -> TestCase:
        changed = False

        if payload.title is not None and payload.title != test_case.title:
            test_case.title = payload.title
            changed = True
        if payload.description is not None and payload.description != test_case.description:
            test_case.description = payload.description
            changed = True
        if payload.category is not None and payload.category != test_case.category:
            test_case.category = payload.category
            changed = True
        if payload.severity is not None and payload.severity != test_case.severity:
            test_case.severity = payload.severity
            changed = True
        if payload.expected_result is not None and payload.expected_result != test_case.expected_result:
            test_case.expected_result = payload.expected_result
            changed = True
        destructive_changed = payload.is_destructive is not None and payload.is_destructive != test_case.is_destructive

        new_def = dict(test_case.structured_definition or {})
        if payload.structured_definition is not None:
            new_def = dict(payload.structured_definition)
            if test_case.module_type == "frontend":
                new_def = _with_matching_script(test_case.title, test_case.structured_definition or {}, new_def)
            _validate_structured_definition(test_case.module_type, new_def)
            # Plan assignment is server-owned: edits can neither change nor forge it.
            stored_def = test_case.structured_definition or {}
            for key in ("capability_id", "plan_id", "functional_case_id", "destructive_reason", "destructive_set_by"):
                new_def.pop(key, None)
                if key in stored_def:
                    new_def[key] = stored_def[key]
            changed = True

        if payload.priority is not None and new_def.get("priority") != payload.priority:
            new_def["priority"] = payload.priority
            changed = True

        if destructive_changed:
            # A label only: what the test does is the same, so a test that is ready to run stays ready.
            test_case.is_destructive = bool(payload.is_destructive)
            new_def["destructive_set_by"] = "user"
            new_def["destructive_reason"] = (
                "You marked it as destructive." if payload.is_destructive else "You marked it as not destructive."
            )
            test_case.structured_definition = new_def
            _record_audit(
                self.db,
                user_id=self._reviewer_id(),
                project_id=test_case.project_id,
                action="test_case.destructive_set",
                entity_id=test_case.id,
                metadata={"is_destructive": test_case.is_destructive},
            )
            if not changed:
                self.db.commit()
                self.db.refresh(test_case)

        if changed:
            test_case.structured_definition = new_def
            test_case.version += 1
            # Changed tests are approved by themselves, like new ones. The check above has passed.
            test_case.approval_status = "approved"
            test_case.approved_by = self._reviewer_id()
            test_case.approved_at = utc_now()
            test_case.rejection_reason = None

            _record_audit(
                self.db,
                user_id=self._reviewer_id(),
                project_id=test_case.project_id,
                action="test_case.updated",
                entity_id=test_case.id,
                metadata={"version": test_case.version, "approved": "automatically"},
            )
            self.db.commit()
            self.db.refresh(test_case)

        return test_case

    def approve_test_case(
        self,
        test_case: TestCase,
        *,
        confirm_destructive: bool = False,
    ) -> TestCase:
        if test_case.is_destructive and not confirm_destructive:
            raise ValueError(
                f"Test case {test_case.id} is marked destructive and requires confirm_destructive=true."
            )

        _validate_structured_definition(test_case.module_type, test_case.structured_definition)
        reviewer_id = self._reviewer_id()
        test_case.approval_status = "approved"
        test_case.approved_by = reviewer_id
        test_case.approved_at = utc_now()
        test_case.rejection_reason = None

        _record_audit(
            self.db,
            user_id=reviewer_id,
            project_id=test_case.project_id,
            action="test_case.approved",
            entity_id=test_case.id,
            metadata={"version": test_case.version},
        )
        self.db.commit()
        self.db.refresh(test_case)
        return test_case

    def reject_test_case(self, test_case: TestCase, reason: str | None = None) -> TestCase:
        reviewer_id = self._reviewer_id()
        test_case.approval_status = "rejected"
        test_case.approved_by = None
        test_case.approved_at = None
        test_case.rejection_reason = reason

        _record_audit(
            self.db,
            user_id=reviewer_id,
            project_id=test_case.project_id,
            action="test_case.rejected",
            entity_id=test_case.id,
            metadata={"version": test_case.version, "reason": reason},
        )
        self.db.commit()
        self.db.refresh(test_case)
        return test_case

    def batch_approve(
        self,
        project_id: int,
        test_case_ids: list[int],
        *,
        confirm_destructive: bool = False,
    ) -> list[TestCase]:
        cases = (
            self.db.query(TestCase)
            .filter(TestCase.project_id == project_id, TestCase.id.in_(test_case_ids))
            .all()
        )
        found_ids = {c.id for c in cases}
        missing = [tid for tid in test_case_ids if tid not in found_ids]
        if missing:
            raise ValueError(f"Test case IDs not found in project {project_id}: {missing}")

        if any(c.is_destructive for c in cases) and not confirm_destructive:
            raise ValueError(
                "Batch contains destructive test cases; set confirm_destructive=true to approve."
            )

        reviewer_id = self._reviewer_id()
        now = utc_now()
        for c in cases:
            _validate_structured_definition(c.module_type, c.structured_definition)
            c.approval_status = "approved"
            c.approved_by = reviewer_id
            c.approved_at = now
            c.rejection_reason = None
            _record_audit(
                self.db,
                user_id=reviewer_id,
                project_id=project_id,
                action="test_case.batch_approved",
                entity_id=c.id,
                metadata={"version": c.version},
            )

        self.db.commit()
        for c in cases:
            self.db.refresh(c)
        return cases

    def verify_approved_for_execution(
        self,
        project_id: int,
        module_type: str,
        test_case_ids: list[int],
    ) -> list[TestCase]:
        """Enforce that only validated, approved test versions can enter the execution queue."""
        cases = (
            self.db.query(TestCase)
            .filter(
                TestCase.project_id == project_id,
                TestCase.module_type == module_type,
                TestCase.id.in_(test_case_ids),
            )
            .all()
        )
        by_id = {c.id: c for c in cases}
        missing = [tid for tid in test_case_ids if tid not in by_id]
        if missing:
            raise ValueError(f"Test cases not found for module '{module_type}': {missing}")

        unapproved = [
            c.id for c in cases if c.approval_status != "approved" or c.approved_at is None
        ]
        if unapproved:
            raise PermissionError(
                f"Cannot queue unapproved or invalidated test cases: {unapproved}"
            )

        for c in cases:
            _validate_structured_definition(c.module_type, c.structured_definition)

        return [by_id[tid] for tid in test_case_ids]
