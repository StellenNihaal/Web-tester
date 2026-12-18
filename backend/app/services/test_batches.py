"""Test batches: the test cases that one generation job wrote."""
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.job import BackgroundJob
from app.models.execution import TestResult, TestRun
from app.models.test_case import TestCase


def list_test_batches(db: Session, project_id: int, module_type: str) -> list[dict[str, Any]]:
    """Newest first. `number` counts the project's own batches of this module, starting at 1."""
    rows = (
        db.query(
            BackgroundJob.id,
            BackgroundJob.created_at,
            func.max(TestCase.crawl_batch_id),  # one job reads the pages of one crawl
            func.count(TestCase.id),
        )
        .join(TestCase, TestCase.generation_job_id == BackgroundJob.id)
        .filter(TestCase.project_id == project_id, TestCase.module_type == module_type)
        .group_by(BackgroundJob.id, BackgroundJob.created_at)
        .order_by(BackgroundJob.id.asc())
        .all()
    )
    batches = [
        {
            "id": job_id,
            "number": number,
            "crawl_batch_id": crawl_batch_id,
            "test_case_count": count,
            "created_at": created_at,
        }
        for number, (job_id, created_at, crawl_batch_id, count) in enumerate(rows, start=1)
    ]
    return batches[::-1]


def add_batch_numbers(db: Session, project_id: int, module_type: str, runs: list[TestRun]) -> list[TestRun]:
    """Sets `test_batch_numbers` on each run: the batches its tests came from, as numbered in list_test_batches."""
    number_of = {b["id"]: b["number"] for b in list_test_batches(db, project_id, module_type)}
    run_ids = {run.id for run in runs}
    found: dict[int, set[int]] = {run_id: set() for run_id in run_ids}
    if run_ids and number_of:
        results = (
            db.query(TestResult.test_run_id, TestCase.generation_job_id)
            .join(TestCase, TestCase.id == TestResult.test_case_id)
            .filter(TestResult.test_run_id.in_(run_ids), TestCase.generation_job_id.isnot(None))
            .distinct()
        )
        for run_id, job_id in results:
            found[run_id].add(number_of[job_id])
        # A run that waits or just started has no results yet; its job knows the tests.
        waiting = {run_id for run_id, numbers in found.items() if not numbers}
        if waiting:
            job_of_test = dict(
                db.query(TestCase.id, TestCase.generation_job_id).filter(
                    TestCase.project_id == project_id, TestCase.generation_job_id.isnot(None)
                )
            )
            jobs = db.query(BackgroundJob.result_reference, BackgroundJob.request_payload).filter(
                BackgroundJob.project_id == project_id, BackgroundJob.job_type == f"{module_type}_execution"
            )
            for reference, payload in jobs:
                run_id = (reference or {}).get("run_id")
                if run_id in waiting:
                    tests = (payload or {}).get("test_case_ids") or []
                    found[run_id] = {number_of[job_of_test[t]] for t in tests if job_of_test.get(t) in number_of}
    for run in runs:
        run.test_batch_numbers = sorted(found[run.id])
    return runs
