"""Resolve plan scenarios to persisted TestCase rows by stable identifiers, never by position."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Optional

from sqlalchemy.orm import Session

from app.models.test_case import TestCase
from app.security.execution_policy import ExecutionPolicyError
from app.testing_library.orchestrator import CapabilityPlanItem
from app.testing_library.scenario_model import FunctionalTestCase

# TestGeneratorService writes rows for these two capabilities without capability/plan labels.
# Every other capability must match on a persisted capability_id.
_UNLABELLED_CAPABILITY_MODULES = {"api_testing": "backend", "form_testing": "frontend"}


class CaseMappingError(ExecutionPolicyError):
    """Raised when a scenario cannot be tied to exactly one persisted TestCase."""

    def __init__(self, message: str, *, reason: Literal["MISSING", "DUPLICATE", "MISMATCH"]) -> None:
        super().__init__(message, code=f"CASE_MAPPING_{reason}")


@dataclass(frozen=True)
class ResolvedCase:
    """One persisted TestCase and the plan scenario assigned to it (None for id-only plan items)."""

    test_case: TestCase
    functional_case_id: str
    functional_case: Optional[FunctionalTestCase] = None


def _persisted(test_case: TestCase) -> dict[str, Any]:
    sdef = test_case.structured_definition
    return sdef if isinstance(sdef, dict) else {}


def persisted_functional_case_id(test_case: TestCase) -> str | None:
    sdef = _persisted(test_case)
    value = sdef.get("functional_case_id") or sdef.get("test_case_id")
    return str(value) if value else None


def module_type_for(fc: FunctionalTestCase) -> Literal["frontend", "backend"]:
    """Map FunctionalTestCase execution scope to the existing MySQL testcase_module_enum."""
    if fc.execution_scope == "backend":
        return "backend"
    if fc.execution_scope == "combined" and fc.steps and all(s.scope == "backend" for s in fc.steps):
        return "backend"
    return "frontend"


def scenario_reference_id(raw: Mapping[str, Any]) -> str | None:
    """Return the functional case ID a raw scenario refers to, rejecting conflicting values."""
    ids = {str(raw[k]) for k in ("functional_case_id", "test_case_id") if raw.get(k)}
    if len(ids) > 1:
        raise CaseMappingError(
            f"Scenario carries conflicting functional case IDs {sorted(ids)}.", reason="MISMATCH"
        )
    return ids.pop() if ids else None


def scenario_db_id(raw: Mapping[str, Any]) -> int | None:
    value = raw.get("test_case_db_id")
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CaseMappingError(f"Invalid test_case_db_id '{value}'.", reason="MISMATCH") from exc


def index_functional_cases(
    capability_id: str, cases: Iterable[FunctionalTestCase]
) -> dict[str, FunctionalTestCase]:
    """Index scenarios by functional case ID, rejecting duplicates and other capabilities' cases."""
    indexed: dict[str, FunctionalTestCase] = {}
    for fc in cases:
        if fc.test_case_id in indexed:
            raise CaseMappingError(
                f"Duplicate functional_case_id '{fc.test_case_id}' in capability '{capability_id}'.",
                reason="DUPLICATE",
            )
        if fc.capability_id and fc.capability_id != capability_id:
            raise CaseMappingError(
                f"Scenario '{fc.test_case_id}' belongs to capability '{fc.capability_id}', "
                f"not '{capability_id}'.",
                reason="MISMATCH",
            )
        indexed[fc.test_case_id] = fc
    return indexed


def verify_case_assignment(
    test_case: TestCase,
    *,
    project_id: int,
    capability_id: str,
    plan_id: str | None,
    functional_case_id: str | None = None,
) -> str:
    """Check a persisted row against the plan and return its functional case ID.

    Identity comes from the row itself; plan and payload values are only compared with it.
    """
    if test_case.project_id != project_id:
        raise CaseMappingError(
            f"TestCase {test_case.id} does not belong to project {project_id}.", reason="MISMATCH"
        )

    sdef = _persisted(test_case)
    row_capability = sdef.get("capability_id")
    if row_capability:
        if row_capability != capability_id:
            raise CaseMappingError(
                f"TestCase {test_case.id} is assigned to capability '{row_capability}', "
                f"not '{capability_id}'.",
                reason="MISMATCH",
            )
    elif _UNLABELLED_CAPABILITY_MODULES.get(capability_id) != test_case.module_type:
        raise CaseMappingError(
            f"TestCase {test_case.id} has no persisted assignment to capability '{capability_id}'.",
            reason="MISMATCH",
        )

    row_plan = sdef.get("plan_id")
    if row_plan and row_plan != plan_id:
        raise CaseMappingError(
            f"TestCase {test_case.id} belongs to plan '{row_plan}', not '{plan_id}'.",
            reason="MISMATCH",
        )

    row_case_id = persisted_functional_case_id(test_case)
    if row_case_id is None:
        raise CaseMappingError(
            f"TestCase {test_case.id} has no persisted functional_case_id.", reason="MISSING"
        )
    if functional_case_id is not None and functional_case_id != row_case_id:
        raise CaseMappingError(
            f"TestCase {test_case.id} is functional case '{row_case_id}', not '{functional_case_id}'.",
            reason="MISMATCH",
        )
    return row_case_id


def load_project_cases(db: Session, project_id: int, case_ids: Iterable[int]) -> dict[int, TestCase]:
    """Load TestCases by ID within one project, rejecting unknown and cross-project IDs."""
    wanted = set(case_ids)
    if not wanted:
        return {}
    rows = db.query(TestCase).filter(TestCase.project_id == project_id, TestCase.id.in_(wanted)).all()
    found = {tc.id: tc for tc in rows}
    missing = sorted(wanted - found.keys())
    if missing:
        raise CaseMappingError(
            f"TestCase ID(s) {missing} do not exist or do not belong to project {project_id}.",
            reason="MISSING",
        )
    return found


def _is_candidate(test_case: TestCase, capability_id: str) -> bool:
    row_capability = _persisted(test_case).get("capability_id")
    if row_capability:
        return row_capability == capability_id
    return _UNLABELLED_CAPABILITY_MODULES.get(capability_id) == test_case.module_type


def _resolve_item(
    item: CapabilityPlanItem,
    *,
    project_id: int,
    plan_id: str,
    supported_modules: set[str],
    rows: dict[int, TestCase],
    approved_ids: list[int],
    claimed: set[int],
) -> list[ResolvedCase]:
    cid = item.capability_id
    scenarios = index_functional_cases(cid, item.functional_cases)
    assigned: dict[str, TestCase] = {}

    def assign(test_case: TestCase, case_id: str) -> None:
        if test_case.id in claimed:
            raise CaseMappingError(
                f"TestCase {test_case.id} is mapped more than once in plan '{plan_id}'.",
                reason="DUPLICATE",
            )
        if case_id in assigned:
            raise CaseMappingError(
                f"Functional case '{case_id}' in capability '{cid}' maps to multiple TestCases.",
                reason="DUPLICATE",
            )
        if scenarios and case_id not in scenarios:
            raise CaseMappingError(
                f"TestCase {test_case.id} ('{case_id}') has no scenario in capability '{cid}'.",
                reason="MISMATCH",
            )
        claimed.add(test_case.id)
        assigned[case_id] = test_case

    for raw in item.raw_scenarios:
        db_id = scenario_db_id(raw)
        if db_id is None:
            continue
        for key, expected in (("capability_id", cid), ("plan_id", plan_id)):
            if raw.get(key) and raw[key] != expected:
                raise CaseMappingError(
                    f"Scenario for TestCase {db_id} declares {key} '{raw[key]}', expected '{expected}'.",
                    reason="MISMATCH",
                )
        case_id = verify_case_assignment(
            rows[db_id],
            project_id=project_id,
            capability_id=cid,
            plan_id=plan_id,
            functional_case_id=scenario_reference_id(raw),
        )
        assign(rows[db_id], case_id)

    # Explicitly approved IDs only fill scenarios that this capability owns and has not mapped yet.
    for db_id in approved_ids:
        row = rows[db_id]
        case_id = persisted_functional_case_id(row)
        if db_id not in claimed and case_id in scenarios and _is_candidate(row, cid):
            verify_case_assignment(row, project_id=project_id, capability_id=cid, plan_id=plan_id)
            assign(row, case_id)

    unmapped = sorted(scenarios.keys() - assigned.keys())
    if unmapped or not assigned:
        raise CaseMappingError(
            f"Capability '{cid}' requires persisted, server-approved TestCase IDs for execution; "
            f"unmapped scenarios: {unmapped}.",
            reason="MISSING",
        )

    resolved: list[ResolvedCase] = []
    for case_id in scenarios or assigned:
        row, fc = assigned[case_id], scenarios.get(case_id)
        if row.module_type not in supported_modules:
            raise CaseMappingError(
                f"TestCase {row.id} is a {row.module_type} case, which capability '{cid}' cannot execute.",
                reason="MISMATCH",
            )
        if fc is not None and module_type_for(fc) != row.module_type:
            raise CaseMappingError(
                f"Scenario '{case_id}' and TestCase {row.id} disagree on frontend/backend scope.",
                reason="MISMATCH",
            )
        resolved.append(ResolvedCase(test_case=row, functional_case_id=case_id, functional_case=fc))
    return resolved


def resolve_plan_cases(
    db: Session,
    *,
    project_id: int,
    plan_id: str,
    items: list[tuple[CapabilityPlanItem, str]],
    approved_ids: list[int],
    inactive_capabilities: set[str],
) -> list[list[ResolvedCase]]:
    """Resolve each (plan item, capability module type) to its own TestCases.

    The whole plan is checked together, so one TestCase can never be claimed by two capabilities.
    """
    approved = list(dict.fromkeys(approved_ids))
    raw_ids = [scenario_db_id(raw) for item, _ in items for raw in item.raw_scenarios]
    rows = load_project_cases(db, project_id, [*approved, *(i for i in raw_ids if i is not None)])

    claimed: set[int] = set()
    resolved = [
        _resolve_item(
            item,
            project_id=project_id,
            plan_id=plan_id,
            supported_modules={"frontend", "backend"} if module == "combined" else {module},
            rows=rows,
            approved_ids=approved,
            claimed=claimed,
        )
        for item, module in items
    ]

    unassigned = [
        db_id
        for db_id in approved
        if db_id not in claimed
        and not any(_is_candidate(rows[db_id], cid) for cid in inactive_capabilities)
    ]
    if unassigned:
        raise CaseMappingError(
            f"Approved TestCase ID(s) {unassigned} do not match any scenario in plan '{plan_id}'.",
            reason="MISMATCH",
        )
    return resolved


def resolve_job_cases(
    db: Session,
    payload: Mapping[str, Any],
    *,
    project_id: int,
    module_type: str,
) -> list[tuple[TestCase, str, dict[str, Any] | None]]:
    """Re-resolve a queued job's cases from current rows, in plan order.

    Returns (TestCase, functional_case_id, scenario); scenario is None for id-only plan items.
    Jobs queued before `case_mapping` existed are matched on persisted functional IDs.
    """
    case_ids = [int(x) for x in (payload.get("test_case_ids") or [])]
    if not case_ids:
        raise CaseMappingError("Job has no TestCase IDs to execute.", reason="MISSING")
    if len(case_ids) != len(set(case_ids)):
        raise CaseMappingError("Job lists a TestCase ID more than once.", reason="DUPLICATE")

    mapping = payload.get("case_mapping")
    if mapping is not None and set(mapping) != {str(i) for i in case_ids}:
        raise CaseMappingError("Job case_mapping does not match its TestCase IDs.", reason="MISMATCH")

    scenarios: dict[str, dict[str, Any]] = {}
    for fc in payload.get("functional_cases") or []:
        case_id = str(fc.get("test_case_id") or "")
        if case_id in scenarios:
            raise CaseMappingError(
                f"Duplicate functional_case_id '{case_id}' in job.", reason="DUPLICATE"
            )
        scenarios[case_id] = fc
    if scenarios and len(scenarios) != len(case_ids):
        raise CaseMappingError("Job scenarios and TestCases are not one-to-one.", reason="MISMATCH")

    rows = load_project_cases(db, project_id, case_ids)
    resolved: list[tuple[TestCase, str, dict[str, Any] | None]] = []
    seen: set[str] = set()
    for db_id in case_ids:
        row = rows[db_id]
        case_id = verify_case_assignment(
            row,
            project_id=project_id,
            capability_id=str(payload.get("capability_id") or ""),
            plan_id=payload.get("plan_id"),
            functional_case_id=mapping[str(db_id)] if mapping is not None else None,
        )
        if case_id in seen:
            raise CaseMappingError(
                f"Functional case '{case_id}' maps to multiple TestCases in job.", reason="DUPLICATE"
            )
        seen.add(case_id)
        if scenarios and case_id not in scenarios:
            raise CaseMappingError(
                f"TestCase {db_id} ('{case_id}') has no scenario in job.", reason="MISSING"
            )
        if row.module_type != module_type:
            raise CaseMappingError(
                f"TestCase {db_id} is a {row.module_type} case in a {module_type} job.",
                reason="MISMATCH",
            )
        resolved.append((row, case_id, scenarios.get(case_id)))
    return resolved
