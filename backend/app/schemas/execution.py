from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class FrontendRunCreate(BaseModel):
    test_case_ids: list[int] = Field(..., min_length=1)
    browser: Literal["chromium"] = "chromium"
    viewport_width: int = Field(default=1920, ge=320, le=3840)
    viewport_height: int = Field(default=1080, ge=240, le=2160)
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
    viewport_width: int = Field(default=1920, ge=320, le=3840)
    viewport_height: int = Field(default=1080, ge=240, le=2160)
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
    status: str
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
    status: str
    celery_task_id: Optional[str] = None
    total_tests: int
    passed_tests: int
    failed_tests: int
    error_tests: int
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class CombinedRunResponse(BaseModel):
    frontend_run: Optional[TestRunResponse] = None
    backend_run: Optional[TestRunResponse] = None
