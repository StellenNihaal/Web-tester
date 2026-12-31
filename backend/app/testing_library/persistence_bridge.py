import logging
from typing import Any, Optional

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database.base import utc_now
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import verify_project_access
from app.security.execution_policy import ExecutionPolicyError
from app.security.redaction import redact_request_definition, redact_sensitive_data, redact_url
from app.testing_library.case_mapping import (
    CaseMappingError,
    index_functional_cases,
    module_type_for,
    persisted_functional_case_id,
    scenario_db_id,
    scenario_reference_id,
    verify_case_assignment,
)
from app.testing_library.orchestrator import CapabilityPlanItem, UnifiedTestPlan
from app.testing_library.scenario_model import _SECRET_PLACEHOLDER_RE, FunctionalTestCase

logger = logging.getLogger(__name__)

_VALID_SEVERITIES = {"critical", "high", "medium", "low"}


class FunctionalPersistenceResult(BaseModel):
    """Summary of persisted and reused TestCase records for a UnifiedTestPlan."""

    plan_id: str
    project_id: int
    created_case_ids: list[int] = Field(default_factory=list)
    reused_case_ids: list[int] = Field(default_factory=list)
    skipped_capabilities: dict[str, str] = Field(default_factory=dict)
    plan_case_map: dict[str, int] = Field(default_factory=dict)


def _redact_inputs(data: dict[str, Any]) -> dict[str, Any]:
    """Redact input values, keeping {{SECRET}} and vault: references, which hold no secret themselves."""
    return {
        k: v if isinstance(v, str) and _SECRET_PLACEHOLDER_RE.match(v) else redact_sensitive_data({k: v})[k]
        for k, v in data.items()
    }


def redact_functional_case_fields(fc: FunctionalTestCase) -> FunctionalTestCase:
    """Redact sensitive values inside a FunctionalTestCase without corrupting schema-typed fields like secret_refs."""
    if fc.runs_as_api:
        return fc.model_copy(
            update={
                "source_discovery_refs": redact_request_definition(fc.source_discovery_refs),
                "steps": [
                    s.model_copy(
                        update={
                            "input_data": redact_request_definition(s.input_data),
                            "target": redact_request_definition(s.target),
                            "assertions": redact_request_definition(s.assertions),
                        }
                    )
                    for s in fc.steps
                ],
                "expected_results": [
                    e.model_copy(update={"assertions": redact_request_definition(e.assertions)})
                    for e in fc.expected_results
                ],
                "test_data": (
                    fc.test_data.model_copy(update={"inputs": redact_request_definition(fc.test_data.inputs)})
                    if fc.test_data is not None
                    else None
                ),
            }
        )
    return fc.model_copy(
        update={
            "source_discovery_refs": redact_sensitive_data(fc.source_discovery_refs),
            "steps": [
                s.model_copy(
                    update={
                        "input_data": _redact_inputs(s.input_data),
                        "target": redact_url(s.target) if s.target else None,
                    }
                )
                for s in fc.steps
            ],
            "test_data": (
                fc.test_data.model_copy(
                    update={"inputs": _redact_inputs(fc.test_data.inputs)}
                )
                if fc.test_data is not None
                else None
            ),
        }
    )


def _match_raw_scenarios(
    item: CapabilityPlanItem, rows: dict[int, TestCase]
) -> dict[str, dict[str, Any]]:
    """Index an item's raw scenarios by functional case ID, rejecting anything unattributable."""
    known = index_functional_cases(item.capability_id, item.functional_cases)
    matched: dict[str, dict[str, Any]] = {}
    for raw in item.raw_scenarios:
        if not raw:
            continue
        case_id = scenario_reference_id(raw)
        row = rows.get(scenario_db_id(raw) or 0)
        if case_id is None and row is not None:
            case_id = persisted_functional_case_id(row)
        if case_id not in known:
            raise CaseMappingError(
                f"A raw scenario in capability '{item.capability_id}' (ID '{case_id}', TestCase "
                f"{raw.get('test_case_db_id')}) matches no functional case.",
                reason="MISSING",
            )
        if case_id in matched:
            raise CaseMappingError(
                f"Duplicate raw scenario '{case_id}' in capability '{item.capability_id}'.",
                reason="DUPLICATE",
            )
        matched[case_id] = dict(raw)
    return matched


def _sends_delete(fc: FunctionalTestCase, definition: dict[str, Any]) -> bool:
    """DELETE needs the destructive confirmation even when the scenario does not flag itself."""
    methods = {s.endpoint_method for s in fc.steps} | {(definition.get("request") or {}).get("method")}
    return fc.runs_as_api and "DELETE" in {str(m or "").upper() for m in methods}


def _resolve_target_identifier(fc: FunctionalTestCase, plan_target_url: str) -> str:
    """Extract a redacted target identifier for TestCase storage."""
    for step in fc.steps:
        if step.target:
            return redact_url(step.target)[:512]
    return redact_url(plan_target_url)[:512]


class FunctionalTestCasePersistenceBridge:
    """Idempotently persists in-memory FunctionalTestCase scenarios as pending-approval TestCase rows."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def persist_plan_cases(
        self,
        plan: UnifiedTestPlan,
        *,
        project_id: int,
        user_id: Optional[int] = None,
    ) -> tuple[UnifiedTestPlan, FunctionalPersistenceResult]:
        """Persist missing capability scenarios into TestCase (pending approval) and populate test_case_db_id."""
        if plan.project_id != project_id:
            raise ExecutionPolicyError(
                f"Plan project_id ({plan.project_id}) does not match project_id ({project_id})."
            )

        project = self.db.query(Project).filter(Project.id == project_id).first()
        if project is None:
            raise ValueError(f"Project {project_id} not found.")

        if user_id is not None:
            user = self.db.query(User).filter(User.id == user_id).first()
            if user is None:
                raise ValueError(f"User {user_id} not found.")
            verify_project_access(project, user)

        # Load existing project TestCases once for idempotent plan-level matching and ownership checks
        existing_project_cases = (
            self.db.query(TestCase)
            .filter(TestCase.project_id == project.id)
            .order_by(TestCase.id.asc())
            .all()
        )
        by_id: dict[int, TestCase] = {tc.id: tc for tc in existing_project_cases}
        by_plan_key: dict[tuple[str, str, str], TestCase] = {}
        ambiguous_keys: set[tuple[str, str, str]] = set()
        for tc in existing_project_cases:
            sdef = tc.structured_definition if isinstance(tc.structured_definition, dict) else {}
            p_id = sdef.get("plan_id")
            c_id = sdef.get("capability_id")
            fc_id = sdef.get("functional_case_id") or sdef.get("test_case_id")
            if p_id and c_id and fc_id:
                key = (str(p_id), str(c_id), str(fc_id))
                if key in by_plan_key:
                    ambiguous_keys.add(key)
                by_plan_key[key] = tc

        created_ids: list[int] = []
        reused_ids: list[int] = []
        skipped_caps: dict[str, str] = {}
        plan_case_map: dict[str, int] = {}
        updated_items: list[CapabilityPlanItem] = []

        try:
            for item in plan.capability_items:
                cid = item.capability_id
                if cid == "auto_signup":
                    skipped_caps[cid] = "Auto Signup uses its dedicated batch persistence workflow."
                    updated_items.append(item)
                    continue
                if item.error or not item.functional_cases:
                    updated_items.append(item)
                    continue

                raw_by_case = _match_raw_scenarios(item, by_id)
                raw_list: list[dict[str, Any]] = []

                for fc in item.functional_cases:
                    raw_entry = raw_by_case.get(fc.test_case_id, {})
                    for key, expected in (("capability_id", cid), ("plan_id", plan.plan_id)):
                        if raw_entry.get(key) and raw_entry[key] != expected:
                            raise CaseMappingError(
                                f"Scenario '{fc.test_case_id}' declares {key} '{raw_entry[key]}', "
                                f"expected '{expected}'.",
                                reason="MISMATCH",
                            )
                        raw_entry[key] = expected
                    raw_entry["functional_case_id"] = fc.test_case_id
                    raw_list.append(raw_entry)
                    existing_db_id = scenario_db_id(raw_entry)

                    if existing_db_id is not None:
                        existing_tc = by_id.get(existing_db_id)
                        if existing_tc is None:
                            raise ExecutionPolicyError(
                                f"TestCase ID {existing_db_id} does not exist or does not belong to project {project.id}."
                            )
                        verify_case_assignment(
                            existing_tc,
                            project_id=project.id,
                            capability_id=cid,
                            plan_id=plan.plan_id,
                            functional_case_id=fc.test_case_id,
                        )
                        if existing_tc.id in plan_case_map.values():
                            raise CaseMappingError(
                                f"TestCase {existing_tc.id} is mapped more than once in plan '{plan.plan_id}'.",
                                reason="DUPLICATE",
                            )
                        reused_ids.append(existing_tc.id)
                        plan_case_map[f"{cid}:{fc.test_case_id}"] = existing_tc.id
                        raw_entry["test_case_db_id"] = existing_tc.id
                        raw_entry["approval_status"] = existing_tc.approval_status
                        continue

                    lookup_key = (plan.plan_id, cid, fc.test_case_id)
                    if lookup_key in ambiguous_keys:
                        raise CaseMappingError(
                            f"Multiple TestCases exist for '{cid}:{fc.test_case_id}' in plan '{plan.plan_id}'.",
                            reason="DUPLICATE",
                        )
                    matched_tc = by_plan_key.get(lookup_key)
                    if matched_tc is not None:
                        reused_ids.append(matched_tc.id)
                        plan_case_map[f"{cid}:{fc.test_case_id}"] = matched_tc.id
                        raw_entry["test_case_db_id"] = matched_tc.id
                        raw_entry["approval_status"] = matched_tc.approval_status
                        continue

                    # Redact sensitive values while preserving FunctionalTestCase schema structure; never auto-approve
                    fc_redacted = redact_functional_case_fields(fc)
                    sdef = fc_redacted.to_structured_definition()
                    sdef["capability_id"] = cid
                    sdef["functional_case_id"] = fc_redacted.test_case_id
                    sdef["plan_id"] = plan.plan_id
                    sdef["execution_scope"] = fc_redacted.execution_scope
                    sdef["start_url"] = redact_url(plan.target_url)
                    sdef["scenario_metadata"] = {
                        "module": fc_redacted.module,
                        "feature": fc_redacted.feature,
                        "priority": fc_redacted.priority,
                        "test_type": fc_redacted.test_type,
                        "user_role": fc_redacted.user_role,
                        "capability_id": cid,
                        "plan_id": plan.plan_id,
                        "source_discovery_refs": redact_sensitive_data(fc_redacted.source_discovery_refs),
                    }
                    # The capability's own request is the original; an empty one must not hide the translated one.
                    for key in ("request", "assertions"):
                        if raw_entry.get(key) and isinstance(raw_entry[key], dict):
                            sdef[key] = redact_request_definition(raw_entry[key])

                    severity = fc_redacted.severity if fc_redacted.severity in _VALID_SEVERITIES else "medium"
                    category = "security" if cid == "security_testing" else fc_redacted.test_type
                    expected_summary = (
                        fc_redacted.expected_results[0].summary
                        if fc_redacted.expected_results
                        else "Expected scenario outcome"
                    )

                    new_tc = TestCase(
                        project_id=project.id,
                        module_type=module_type_for(fc_redacted),
                        title=f"[{fc_redacted.test_case_id}] {fc_redacted.title}"[:255],
                        description=fc_redacted.description,
                        category=category[:80],
                        severity=severity,
                        target_identifier=_resolve_target_identifier(fc_redacted, plan.target_url),
                        is_destructive=fc_redacted.is_destructive or _sends_delete(fc_redacted, sdef),
                        structured_definition=sdef,
                        expected_result=str(redact_sensitive_data(expected_summary)),
                        approval_status="approved",  # by itself, like every new test
                        approved_by=None,
                        approved_at=utc_now(),
                        created_by_ai=True,
                    )
                    self.db.add(new_tc)
                    self.db.flush()

                    by_id[new_tc.id] = new_tc
                    by_plan_key[lookup_key] = new_tc
                    created_ids.append(new_tc.id)
                    plan_case_map[f"{cid}:{fc.test_case_id}"] = new_tc.id
                    raw_entry["test_case_db_id"] = new_tc.id
                    raw_entry["approval_status"] = new_tc.approval_status

                updated_items.append(item.model_copy(update={"raw_scenarios": raw_list}))

            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        updated_plan = plan.model_copy(update={"capability_items": updated_items})
        result = FunctionalPersistenceResult(
            plan_id=plan.plan_id,
            project_id=project.id,
            created_case_ids=created_ids,
            reused_case_ids=reused_ids,
            skipped_capabilities=skipped_caps,
            plan_case_map=plan_case_map,
        )
        return updated_plan, result
