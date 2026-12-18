from typing import Any, Optional

from pydantic import BaseModel, Field

from app.schemas.test_generation import PriorityLevel, SeverityLevel, TestCategory


class TestCaseUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=3, max_length=255)
    description: Optional[str] = Field(default=None, min_length=5)
    category: Optional[TestCategory] = Field(default=None, min_length=2, max_length=80)
    severity: Optional[SeverityLevel] = None
    priority: Optional[PriorityLevel] = None
    expected_result: Optional[str] = Field(default=None, min_length=3)
    is_destructive: Optional[bool] = None
    structured_definition: Optional[dict[str, Any]] = None


class ApproveTestCaseRequest(BaseModel):
    confirm_destructive: bool = False


class RejectTestCaseRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=1000)


class BatchApproveRequest(BaseModel):
    test_case_ids: list[int] = Field(..., min_length=1)
    confirm_destructive: bool = False


class BatchApproveResponse(BaseModel):
    project_id: int
    approved_count: int
    approved_ids: list[int]
