from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class SeoCheckRequest(BaseModel):
    crawl_batch_id: Optional[int] = Field(default=None, ge=1)  # default: the newest crawl
    # Ask AI for better titles and descriptions. It never decides what is a problem.
    suggest_texts: bool = False


class SeoPlace(BaseModel):
    url: str
    detail: str = ""


class SeoProblem(BaseModel):
    code: str
    area: str
    severity: Literal["high", "medium", "low"]
    title: str
    why: str
    fix: str
    pages: list[SeoPlace]


class SeoPage(BaseModel):
    url: str
    title: str = ""
    status: Optional[int] = None
    load_ms: Optional[int] = None
    score: int
    problem_count: int


class SeoSuggestion(BaseModel):
    url: str
    title: str = Field(min_length=5, max_length=70)
    description: str = Field(min_length=20, max_length=200)


class SeoResults(BaseModel):
    problems: list[SeoProblem]
    pages: list[SeoPage]
    notes: list[str] = []
    suggestions: list[SeoSuggestion] = []


class SeoReportSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    crawl_batch_id: Optional[int] = None
    score: int
    pages_checked: int
    high_count: int
    medium_count: int
    low_count: int
    created_at: datetime


class SeoReportResponse(SeoReportSummary):
    results: SeoResults
