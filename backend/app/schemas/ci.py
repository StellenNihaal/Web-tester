from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class CiKeyCreate(BaseModel):
    name: str = Field(default="GitHub Action", min_length=1, max_length=80)


class CiKeyResponse(BaseModel):
    id: int
    name: str
    hint: str  # the last characters
    created_at: datetime
    last_used_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class CiKeyCreated(CiKeyResponse):
    key: str  # only in this answer


class CiRunStarted(BaseModel):
    run_ids: list[int]


class CiFailure(BaseModel):
    title: str
    status: Literal["failed", "blocked"]
    reason: str


class CiRunResult(BaseModel):
    status: Literal["running", "passed", "failed"]
    total: int
    passed: int
    failed: int
    blocked: int
    failures: list[CiFailure]
    summary: str  # Markdown for the page of the workflow
