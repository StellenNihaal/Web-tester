import re
from datetime import datetime
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, ValidationInfo, field_validator


def _category_key(value: Any) -> Any:
    """One spelling per category, so "Form Validation" and "form-validation" do not become two groups."""
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") if isinstance(value, str) else value


TestCategory = Annotated[str, BeforeValidator(_category_key)]

ALLOWED_FRONTEND_ACTIONS = Literal[
    "navigate",
    "click",
    "double_click",
    "fill",
    "type",
    "clear",
    "select",
    "select_option",
    "check",
    "uncheck",
    "toggle",
    "restore_value",
    "hover",
    "focus",
    "press",
    "scroll",
    "wait_for_selector",
    "wait_for_element",
    "wait_for_url",
    "wait_for_text",
    "upload_file",
    "download_file",
    "handle_dialog",
    "handle_popup",
    "switch_frame",
    "screenshot",
    "assert_visible",
    "assert_hidden",
    "assert_text",
    "assert_url",
    "assert_title",
    "assert_enabled",
    "assert_disabled",
    "assert_checked",
    "assert_value",
    "assert_attribute",
    "assert_element_count",
    "assert_http_response",
    "check_responsive",
]

PriorityLevel = Literal["P0", "P1", "P2", "P3"]
SeverityLevel = Literal["critical", "high", "medium", "low"]


class FrontendActionStep(BaseModel):
    action: ALLOWED_FRONTEND_ACTIONS
    selector: Optional[str] = None
    role: Optional[str] = None
    name: Optional[str] = None
    accessible_name: Optional[str] = None
    label: Optional[str] = None
    placeholder: Optional[str] = None
    test_id: Optional[str] = None
    text: Optional[str] = None
    xpath: Optional[str] = None
    alternative_selectors: list[str] = Field(default_factory=list)
    target_description: Optional[str] = None
    value: Optional[str] = None
    url: Optional[str] = None
    expected_text: Optional[str] = None
    expected_pattern: Optional[str] = None
    attribute: Optional[str] = None
    expected_count: Optional[int] = Field(default=None, ge=0)
    expected_status: Optional[int] = Field(default=None, ge=100, le=599)
    dialog_action: Optional[Literal["accept", "dismiss"]] = None
    prompt_text: Optional[str] = None
    frame_selector: Optional[str] = None
    file_path: Optional[str] = None
    scroll_y: Optional[int] = None
    timeout_ms: Optional[int] = Field(default=None, ge=500, le=60000)
    viewport_width: Optional[int] = Field(default=None, ge=320, le=3840)
    viewport_height: Optional[int] = Field(default=None, ge=240, le=2160)


class FrontendChecks(BaseModel):
    fail_on_console_error: bool = True
    fail_on_network_5xx: bool = True


class FrontendGeneratedCase(BaseModel):
    test_case_id: str = Field(..., pattern=r"^FE-\d{3,}$")
    title: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=5)
    category: TestCategory = Field(..., min_length=2, max_length=80)
    priority: PriorityLevel
    severity: SeverityLevel
    target_route: str = Field(..., min_length=1, max_length=512)
    preconditions: list[str] = Field(default_factory=list)
    # Read from `script` when the AI wrote one, see playwright_script.
    steps: list[FrontendActionStep] = Field(..., min_length=1)
    script: Optional[str] = Field(default=None, max_length=20_000)
    expected_result: str = Field(..., min_length=3)
    is_destructive: bool = False
    # Whether the browser starts signed in. None: decided from the page the test is about.
    session: Optional[Literal["anonymous", "authenticated"]] = None
    checks: FrontendChecks = Field(default_factory=FrontendChecks)
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)


class FrontendGenerationOutput(BaseModel):
    test_cases: list[FrontendGeneratedCase] = Field(..., min_length=1)


class BackendAssertion(BaseModel):
    expected_status_codes: list[int] = Field(..., min_length=1)
    max_response_time_ms: Optional[int] = Field(default=3000, ge=50, le=60000)
    required_json_keys: list[str] = Field(default_factory=list)
    expected_content_type: Optional[str] = None
    expected_headers: dict[str, str] = Field(default_factory=dict)  # `*` matches any text
    json_schema: Optional[dict[str, Any]] = None
    expected_json: Optional[Any] = None  # fields the response body must contain, with these values
    body_contains: list[str] = Field(default_factory=list)


class BackendRequestSpec(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
    path: str = Field(..., min_length=1, max_length=512)
    path_params: dict[str, Any] = Field(default_factory=dict)
    query_params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    content_type: Optional[str] = None
    body: Optional[Any] = None


class BackendGeneratedCase(BaseModel):
    test_case_id: str = Field(..., pattern=r"^BE-\d{3,}$")
    title: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=5)
    category: TestCategory = Field(..., min_length=2, max_length=80)
    priority: PriorityLevel
    severity: SeverityLevel
    is_destructive: bool = False
    preconditions: list[str] = Field(default_factory=list)
    request: BackendRequestSpec
    assertions: BackendAssertion
    expected_result: str = Field(..., min_length=3)
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)


class BackendGenerationOutput(BaseModel):
    test_cases: list[BackendGeneratedCase] = Field(..., min_length=1)


class GenerateTestsRequest(BaseModel):
    max_cases: int = Field(default=10, ge=1, le=50)
    focus: Optional[str] = Field(default=None, max_length=8000)  # may list every page the user ticked
    crawl_batch_id: Optional[int] = Field(default=None, ge=1)  # frontend only; default: the newest crawl
    cover_all_pages: bool = False  # one round of tests per group of pages; max_cases is then ignored


class TestCaseResponse(BaseModel):
    id: int
    project_id: int
    crawl_batch_id: Optional[int] = None
    generation_job_id: Optional[int] = None
    module_type: str
    title: str
    description: str
    category: str
    severity: str
    target_identifier: str
    is_destructive: bool
    structured_definition: dict[str, Any]
    expected_result: str
    approval_status: str
    version: int
    approved_by: Optional[int] = None
    approved_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    created_by_ai: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("structured_definition")
    @classmethod
    def _with_script(cls, value: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
        """Tests from before scripts existed show one that says the same as their steps."""
        if value.get("script") or not value.get("steps") or value.get("request") or value.get("functional_scenario"):
            return value
        from app.automation.playwright_script import write_script

        script = write_script(str(info.data.get("title") or ""), value["steps"])
        return {**value, "script": script, "script_by": "app"} if script else value


class TestBatchResponse(BaseModel):
    """The tests written by one generation job."""

    id: int  # the job's id, as in TestCaseResponse.generation_job_id
    number: int
    crawl_batch_id: Optional[int] = None
    test_case_count: int
    created_at: datetime


class GenerateTestsResponse(BaseModel):
    project_id: int
    module_type: str
    generated_count: int
    test_cases: list[TestCaseResponse]
