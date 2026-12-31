from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator


class CodeUploadResponse(BaseModel):
    upload_id: str
    size_bytes: int


class CodeOptionsResponse(BaseModel):
    folders_allowed: bool  # whether CODE_FOLDERS is set, so a folder of the server can be read
    ai_available: bool
    ai_may_keep_code: bool  # the backup AI uses free models, whose providers mostly keep what they get for training
    max_upload_bytes: int


class CodeAnalysisRequest(BaseModel):
    """Exactly one source: an uploaded ZIP, or a folder on the server."""

    upload_id: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    folder: Optional[str] = Field(default=None, min_length=1, max_length=500)
    source_name: Optional[str] = Field(default=None, max_length=200)
    # Allows sending parts of the code, with masked secrets, to the AI: for this review, new tests and suggested fixes.
    use_ai: bool = False
    generate_tests: bool = False  # continue with API tests for the endpoints found
    max_cases: int = Field(default=15, ge=1, le=50)

    @model_validator(mode="after")
    def _one_source(self) -> "CodeAnalysisRequest":
        if bool(self.upload_id) == bool(self.folder):
            raise ValueError("Give either upload_id or folder.")
        return self


class AICodeFinding(BaseModel):
    """What the AI must answer for each problem. `code` has to be copied from the file, which is checked."""

    file: str = Field(..., min_length=1, max_length=400)
    code: str = Field(..., min_length=4, max_length=2000)
    severity: Literal["critical", "high", "medium", "low"]
    title: str = Field(..., min_length=3, max_length=160)
    why: str = Field(..., min_length=5, max_length=800)
    fix: str = Field(..., min_length=5, max_length=800)
    fixed_code: str = Field(default="", max_length=3000)


class AIFix(BaseModel):
    """What the AI must answer about a failed test. The change is only shown, never applied."""

    explanation: str = Field(default="", max_length=4000)
    suggested_fix: str = Field(default="", max_length=4000)
    file: Optional[str] = Field(default=None, max_length=400)
    original_code: Optional[str] = Field(default=None, max_length=6000)
    fixed_code: Optional[str] = Field(default=None, max_length=6000)


class CodeAnalysisSummary(BaseModel):
    id: int
    project_id: int
    source_name: str
    ai_used: bool
    files_checked: int
    endpoint_count: int
    critical_count: int
    high_count: int
    medium_count: int
    low_count: int
    created_at: datetime

    model_config = {"from_attributes": True}


class CodeAnalysisResponse(CodeAnalysisSummary):
    results: dict[str, Any]  # languages, frameworks, findings, routes, notes
