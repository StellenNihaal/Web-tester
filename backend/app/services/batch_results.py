"""The newest result of every test of a test batch, however many runs it took to get them.

A test that ran again replaces its older result here. The older results stay in their runs and reports.
"""
from datetime import datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models.execution import TestResult, TestRun
from app.models.test_case import TestCase
from app.services.failure_explanation import result_responses
from app.services.test_batches import add_batch_numbers, list_test_batches

ACTIVE = ("queued", "running")


def _job_of(db: Session, project_id: int, module_type: str, number: int) -> tuple[int | None, int]:
    """(generation job, number of tests) of a batch; number 0 means the tests that belong to no batch."""
    if number == 0:
        count = (
            db.query(func.count(TestCase.id))
            .filter(TestCase.project_id == project_id, TestCase.module_type == module_type, TestCase.generation_job_id.is_(None))
            .scalar()
        )
        return None, int(count or 0)
    batch = next((b for b in list_test_batches(db, project_id, module_type) if b["number"] == number), None)
    if batch is None:
        raise LookupError(f"Test batch {number} does not exist.")
    return batch["id"], batch["test_case_count"]


def _newest_ids(db: Session, project_id: int, module_type: str):
    """The newest result of each test that has one. A test that was never run because a run was cancelled is skipped."""
    return (
        db.query(func.max(TestResult.id))
        .join(TestRun, TestRun.id == TestResult.test_run_id)
        .filter(TestRun.project_id == project_id, TestRun.module_type == module_type, TestResult.status != "skipped")
        .group_by(TestResult.test_case_id)
    )


def _active_runs(db: Session, project_id: int, module_type: str) -> list[TestRun]:
    runs = (
        db.query(TestRun)
        .filter(TestRun.project_id == project_id, TestRun.module_type == module_type, TestRun.status.in_(ACTIVE))
        .all()
    )
    return add_batch_numbers(db, project_id, module_type, runs)


def batch_overview(db: Session, project_id: int, module_type: str) -> list[dict[str, Any]]:
    """Every batch that has been run, newest run first, counted by the newest result of each test."""
    number_of = {b["id"]: b["number"] for b in list_test_batches(db, project_id, module_type)}
    size = {b["number"]: b["test_case_count"] for b in list_test_batches(db, project_id, module_type)}
    rows = (
        db.query(TestResult.status, TestResult.executed_at, TestResult.response_snapshot, TestCase.generation_job_id)
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .filter(TestResult.id.in_(_newest_ids(db, project_id, module_type)))
        .all()
    )
    found: dict[int, dict[str, Any]] = {}

    def entry(number: int) -> dict[str, Any]:
        if number not in found:
            found[number] = {
                "number": number, "test_case_count": size.get(number, 0), "tested": 0, "passed": 0,
                "failed": 0, "blocked": 0, "with_warnings": 0, "last_run_at": None, "active_run_ids": [],
            }
        return found[number]

    for status, executed_at, snapshot, job_id in rows:
        batch = entry(number_of.get(job_id, 0) if job_id else 0)
        batch["tested"] += 1
        key = {"passed": "passed", "failed": "failed"}.get(status, "blocked")
        batch[key] += 1
        if status == "passed" and isinstance(snapshot, dict) and snapshot.get("functional_outcome") == "PASSED_WITH_WARNINGS":
            batch["with_warnings"] += 1
        if batch["last_run_at"] is None or executed_at > batch["last_run_at"]:
            batch["last_run_at"] = executed_at
    for run in _active_runs(db, project_id, module_type):
        for number in run.test_batch_numbers or [0]:
            batch = entry(number)
            batch["active_run_ids"].append(run.id)
            batch["last_run_at"] = max(filter(None, [batch["last_run_at"], run.created_at]))
    for batch in found.values():
        if batch["number"] == 0:
            batch["test_case_count"] = _job_of(db, project_id, module_type, 0)[1]
    return sorted(found.values(), key=lambda b: (b["last_run_at"] or datetime.min, b["number"]), reverse=True)


def batch_results(db: Session, project_id: int, module_type: str, number: int) -> dict[str, Any]:
    """The newest result of each test of the batch, in the order of the tests, and the runs they came from."""
    job_id, count = _job_of(db, project_id, module_type, number)
    in_batch = TestCase.generation_job_id.is_(None) if job_id is None else TestCase.generation_job_id == job_id
    results = (
        db.query(TestResult)
        .options(joinedload(TestResult.artifacts))
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .filter(TestResult.id.in_(_newest_ids(db, project_id, module_type)), in_batch, TestCase.project_id == project_id)
        .order_by(TestCase.id.asc())
        .all()
    )
    run_ids = {r.test_run_id for r in results}
    active = [r for r in _active_runs(db, project_id, module_type) if number in (r.test_batch_numbers or [0])]
    runs = db.query(TestRun).filter(TestRun.id.in_(run_ids)).all() if run_ids else []
    runs = add_batch_numbers(db, project_id, module_type, runs)
    return {
        "number": number,
        "test_case_count": count,
        "results": result_responses(db, results),
        "runs": sorted({r.id: r for r in [*runs, *active]}.values(), key=lambda r: r.id, reverse=True),
        "active_run_ids": [r.id for r in active],
    }
