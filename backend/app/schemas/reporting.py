from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel


class BugReportStatusUpdate(BaseModel):
    status: Literal["open", "acknowledged", "resolved"]


class BugReportResponse(BaseModel):
    id: int
    project_id: int
    test_result_id: int
    module_type: str
    title: str
    severity: str
    route_or_endpoint: str
    expected_result: str
    actual_result: str
    details_json: dict[str, Any]
    status: str
    confirmation: Optional[str] = None  # why it is a confirmed bug; null while it is only a possible one
    created_at: datetime

    model_config = {"from_attributes": True}


class ExecutionTimingSchema(BaseModel):
    queue_wait_ms: Optional[int] = None
    overall_execution_duration_ms: Optional[int] = None
    sum_test_durations_ms: Optional[int] = None
    browser_and_overhead_ms: Optional[int] = None


class ExecutionSummarySchema(BaseModel):
    execution_id: int
    project_id: int
    project_name: str
    website_url: str
    environment: str
    execution_type: str
    queued_at: Optional[datetime] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    total_duration_ms: Optional[int] = None
    timing: ExecutionTimingSchema = ExecutionTimingSchema()
    overall_status: str


class TestStatisticsSchema(BaseModel):
    total_test_cases: int
    executed_test_cases: int
    passed_tests: int
    passed_with_warnings_tests: int = 0
    failed_tests: int
    blocked_tests: int
    skipped_tests: int
    inconclusive_tests: int
    infrastructure_errors: int = 0
    confirmed_bugs: int = 0
    suspected_failures: int = 0
    pass_percentage: float
    warning_percentage: float = 0.0
    failure_percentage: float


class RedactedEvidenceItemSchema(BaseModel):
    id: int
    artifact_type: str
    file_path: str
    mime_type: str
    size_bytes: int
    download_url: str
    created_at: datetime


class EvidenceCountsSchema(BaseModel):
    unique_js_errors: int = 0
    total_js_error_occurrences: int = 0
    first_party_error_count: int = 0
    third_party_error_count: int = 0
    unknown_origin_error_count: int = 0
    correlated_api_request_count: int = 0
    uncorrelated_api_request_count: int = 0


class ExecutionEvidenceBundleSchema(BaseModel):
    screenshots: list[RedactedEvidenceItemSchema]
    videos: list[RedactedEvidenceItemSchema]
    traces: list[RedactedEvidenceItemSchema]
    console_logs: list[Any]
    network_errors: list[dict[str, Any]]
    api_request: Optional[dict[str, Any]] = None
    api_response: Optional[dict[str, Any]] = None
    evidence_counts: Optional[EvidenceCountsSchema] = None


class ExecutionTestCaseResultSchema(BaseModel):
    test_result_id: int
    test_case_id: int
    test_code: Optional[str] = None
    test_title: str
    test_description: Optional[str] = None
    test_type: str
    priority: Optional[str] = None
    execution_status: str
    execution_state: str = "COMPLETED"
    functional_outcome: str = "PASSED"
    bug_classification: Optional[str] = None
    failure_category: str = "PASSED"
    error_code: Optional[str] = None
    original_exception: Optional[str] = None
    confidence: Optional[str] = None
    classification_evidence: Optional[str] = None
    reproduction_count: Optional[int] = None
    timing_breakdown: Optional[dict[str, Any]] = None
    failed_action: Optional[str] = None
    failed_selector: Optional[str] = None
    relevant_action: Optional[str] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    preconditions: list[str]
    test_steps: list[dict[str, Any]]
    # What happened to each of test_steps: passed, failed, error or not_run. Empty when it was not recorded.
    step_outcomes: list[str] = []
    # What the tool decided by itself during each step, in plain words; "" for most steps.
    step_notes: list[str] = []
    expected_result: str
    actual_result: Optional[str] = None
    error_message: Optional[str] = None
    explanation: Optional[str] = None  # the same reason in plain words, for frontend tests
    execution_duration_ms: Optional[int] = None
    related_target: str
    screenshot_references: list[str] = []
    video_reference: Optional[str] = None
    trace_reference: Optional[str] = None
    evidence: ExecutionEvidenceBundleSchema


class ConfirmedBugSummarySchema(BaseModel):
    bug_id: int
    test_result_id: int
    test_case_id: int
    title: str
    severity: str
    classification: Optional[str] = None
    description: Optional[str] = None
    expected_behavior: str
    actual_behavior: str
    failure_reason: Optional[str] = None
    explanation: Optional[str] = None
    suggested_fix: Optional[str] = None
    code_places: Optional[str] = None  # "file:line, file:line"
    related_target: str
    status: str


class SuspectedFailureSummarySchema(BaseModel):
    test_result_id: int
    test_case_id: int
    test_title: str
    execution_status: str
    expected_behavior: str
    actual_behavior: Optional[str] = None
    failure_reason: Optional[str] = None
    explanation: Optional[str] = None
    related_target: str
    note: str


class BugAndFailureSectionSchema(BaseModel):
    failed_test_cases: list[ExecutionTestCaseResultSchema]
    confirmed_bugs: list[ConfirmedBugSummarySchema]
    suspected_failures: list[SuspectedFailureSummarySchema]


class ExecutionReportResponse(BaseModel):
    summary: ExecutionSummarySchema
    statistics: TestStatisticsSchema
    test_case_results: list[ExecutionTestCaseResultSchema]
    bugs_and_failures: BugAndFailureSectionSchema
    generated_at: datetime


class ExecutionReportListItemSchema(BaseModel):
    execution_id: int
    project_id: int
    project_name: str
    execution_type: str
    overall_status: str
    total_test_cases: int
    passed_tests: int
    failed_tests: int
    blocked_tests: int
    pass_percentage: float
    confirmed_bugs_count: int
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    total_duration_ms: Optional[int] = None
