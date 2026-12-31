from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class FrontendRunCreate(BaseModel):
    test_case_ids: list[int] = Field(..., min_length=1)
    browser: Literal["chromium"] = "chromium"
    viewport_width: Optional[int] = Field(default=None, ge=320, le=3840)  # the device of the project
    viewport_height: Optional[int] = Field(default=None, ge=240, le=2160)
    auth_profile_id: Optional[int] = None
    confirm_destructive: bool = False
    async_mode: bool = False


class BackendRunCreate(BaseModel):
    test_case_ids: list[int] = Field(..., min_length=1)
    auth_profile_id: Optional[int] = None
    confirm_destructive: bool = False
    async_mode: bool = False


class CombinedRunCreate(BaseModel):
    frontend_test_case_ids: list[int] = Field(default_factory=list)
    backend_test_case_ids: list[int] = Field(default_factory=list)
    frontend_auth_profile_id: Optional[int] = None
    backend_auth_profile_id: Optional[int] = None
    browser: Literal["chromium"] = "chromium"
    viewport_width: Optional[int] = Field(default=None, ge=320, le=3840)  # the device of the project
    viewport_height: Optional[int] = Field(default=None, ge=240, le=2160)
    confirm_destructive: bool = False
    async_mode: bool = False


class EvidenceArtifactResponse(BaseModel):
    id: int
    test_result_id: int
    artifact_type: str
    file_path: str
    mime_type: str
    size_bytes: int
    created_at: datetime

    model_config = {"from_attributes": True}


class TestResultResponse(BaseModel):
    id: int
    test_run_id: int
    test_case_id: int
    test_title: Optional[str] = None
    status: str
    explanation: Optional[str] = None  # why a frontend test did not pass, or needs a look, in plain words
    with_warnings: bool = False  # passed, but something on the way was not as it should be
    step_outcomes: list[str] = []  # passed, failed, error or not_run for each step of the test
    step_notes: list[str] = []
    review: Optional[dict[str, Any]] = None  # the AI's answer: goal_reached (yes, no, unsure), reason, evidence
    duration_ms: Optional[int] = None
    actual_result: Optional[str] = None
    error_description: Optional[str] = None
    http_status_code: Optional[int] = None
    response_time_ms: Optional[int] = None
    console_errors: Optional[list[Any]] = None
    network_errors: Optional[list[Any]] = None
    redacted_request: Optional[dict[str, Any]] = None
    response_snapshot: Optional[dict[str, Any]] = None
    executed_at: datetime
    artifacts: list[EvidenceArtifactResponse] = []

    model_config = {"from_attributes": True}


class TestRunResponse(BaseModel):
    id: int
    project_id: int
    module_type: str
    auth_profile_id: Optional[int] = None
    browser: Optional[str] = None
    viewport_width: Optional[int] = None
    viewport_height: Optional[int] = None
    environment_name: Optional[str] = None
    status: str
    celery_task_id: Optional[str] = None
    total_tests: int
    passed_tests: int
    failed_tests: int
    error_tests: int
    test_batch_numbers: list[int] = []  # filled where runs are read: the test batches its tests came from
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class BatchSummaryResponse(BaseModel):
    number: int  # 0: tests that belong to no test batch
    test_case_count: int
    tested: int  # tests with a result; each counted once, by its newest result
    passed: int
    failed: int
    blocked: int
    with_warnings: int
    last_run_at: Optional[datetime] = None
    active_run_ids: list[int] = []  # runs of this batch that are waiting or running


class BatchResultsResponse(BaseModel):
    number: int
    test_case_count: int
    results: list[TestResultResponse]  # the newest result of each test that was run
    runs: list[TestRunResponse]  # where those results come from, and the runs still going
    active_run_ids: list[int] = []


class CombinedRunResponse(BaseModel):
    frontend_run: Optional[TestRunResponse] = None
    backend_run: Optional[TestRunResponse] = None
