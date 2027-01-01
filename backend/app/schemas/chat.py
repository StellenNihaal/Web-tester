from datetime import datetime
from typing import Any, Literal, Optional, get_args

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.ai_answer import AIAnswer
from app.schemas.job import BackgroundJobResponse

Verdict = Literal["app", "test", "blocked", "unclear"]
# Forms and screens that an answer can hold: see services/chat_screens.py.
Screen = Literal[
    "add_login", "live_login", "attach_code", "attach_document", "schedule", "share", "plan", "run", "exploration", "tests",
    "runs", "insights", "sources", "general", "environment", "behavior", "files", "github",
    "website", "api", "seo", "code", "bugs",
]


class ChatStart(BaseModel):
    text: Optional[str] = Field(default=None, min_length=1, max_length=4000)
    project_id: Optional[int] = Field(default=None, ge=1)
    ai_model: Optional[str] = Field(default=None, max_length=150)  # for a project that does not exist yet

    @model_validator(mode="after")
    def _about_something(self) -> "ChatStart":
        if self.text is None and self.project_id is None:
            raise ValueError("Give a text, or the project the conversation is about.")
        return self


class ChatText(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


class ProjectDraft(BaseModel):
    """The project the conversation proposes. Nothing is created before the user agrees."""

    name: str = Field(..., min_length=1, max_length=150)
    base_url: str = Field(..., min_length=1, max_length=512)
    api_base_url: Optional[str] = Field(default=None, max_length=512)
    environment_type: Literal["staging", "qa", "sandbox", "production"]
    sign_in: Literal["none", "account"] = "none"
    focus: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("api_base_url", "focus", mode="before")
    @classmethod
    def _empty_is_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


class ApplyPlan(BaseModel):
    test_case_ids: list[int] = Field(..., min_length=1, max_length=500)
    run: bool = True
    confirm_destructive: bool = False


class CodeAttached(BaseModel):
    upload_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")
    source_name: Optional[str] = Field(default=None, max_length=200)
    use_ai: bool = False


class ChatMessageResponse(BaseModel):
    id: int
    role: str
    text: str
    card: Optional[dict[str, Any]] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ChatSessionSummary(BaseModel):
    id: int
    project_id: Optional[int] = None
    project_name: Optional[str] = None
    title: str
    status: Literal["working", "waiting", "idle"]
    activity: Optional[str] = None  # what is going on, in a few words
    created_at: datetime
    updated_at: datetime


class ChatModel(BaseModel):
    ai_model: Optional[str] = Field(default=None, max_length=150)  # an id of GET /ai/models; null: automatic


class ChatSessionResponse(ChatSessionSummary):
    messages: list[ChatMessageResponse]
    # What the user has to answer first: setup, account, plan or run.
    waiting_for: Optional[Literal["setup", "account", "plan", "run"]] = None
    draft: Optional[dict[str, Any]] = None
    thinking: bool = False
    jobs: list[BackgroundJobResponse] = []
    crawl_job_id: Optional[int] = None
    proposed_ids: list[int] = []
    ready_ids: list[int] = []  # approved tests that start when the user says so
    run_ids: list[int] = []  # of the newest run in this conversation
    failed_count: int = 0  # tests of that run nobody looked at yet
    documents: list[dict[str, Any]] = []
    ai_model: Optional[str] = None  # before there is a project; then the project has it


class LiveAction(BaseModel):
    """A step that a running test has done."""

    step: int
    status: Literal["passed", "failed", "error"]
    at: float  # seconds after the test began
    ms: int
    url: str = ""


class LiveRequest(BaseModel):
    method: str
    url: str
    status: Optional[int] = None
    kind: str = ""


class LiveStep(BaseModel):
    """What a running test does right now."""

    test_case_id: int
    title: str
    step: int  # 0 while the first page opens
    steps: int
    label: str
    # opening: the next test, its browser is not there yet; ended: its browser is closed and the result is being saved.
    phase: Literal["opening", "running", "ended"] = "running"
    version: str = ""  # changes with everything that is new
    url: str = ""
    seconds: float = 0
    log: list[LiveAction] = []
    network: list[LiveRequest] = []
    console: list[str] = []


class ChatDecision(AIAnswer):
    """What the AI may answer to a message: one of these fixed actions and a text."""

    action: Literal["answer", "add_tests", "explore", "brief", "run", "rerun_failed", "explain_failures", "stop", "change_draft", "log_in"]
    reply: str = Field(..., min_length=1, max_length=6000)
    # Shown inside the answer, so that nobody is sent to look for them.
    show: list[Screen] = []
    # For log_in: what follows when it worked.
    then: Optional[Literal["explore", "add_tests", "run", "rerun_failed"]] = None
    # What the user may want to say next. Only sent when they click it.
    suggestions: list[str] = []
    focus: Optional[str] = Field(default=None, max_length=1500)
    module: Literal["frontend", "backend"] = "frontend"
    count: int = Field(default=5, ge=1, le=15)
    # For change_draft: only what the user said about the project that is not created yet.
    name: Optional[str] = Field(default=None, max_length=150)
    environment_type: Optional[Literal["staging", "qa", "sandbox", "production"]] = None
    sign_in: Optional[Literal["none", "account"]] = None

    @field_validator("suggestions", mode="before")
    @classmethod
    def _only_usable(cls, value: Any) -> list[str]:
        """A bad suggestion is dropped; it is no reason to lose the answer."""
        texts = [v.strip() for v in value if isinstance(v, str)] if isinstance(value, list) else []
        return [t for t in dict.fromkeys(texts) if 0 < len(t) <= 80][:3]

    @field_validator("show", mode="before")
    @classmethod
    def _only_known(cls, value: Any) -> list[str]:
        names = value if isinstance(value, list) else [value]
        return [n for n in dict.fromkeys(v for v in names if isinstance(v, str)) if n in get_args(Screen)]

    @field_validator("then", mode="before")
    @classmethod
    def _known_step(cls, value: Any) -> Any:
        return value if value in ("explore", "add_tests", "run", "rerun_failed") else None

    @field_validator("count", mode="before")
    @classmethod
    def _within_limits(cls, value: Any) -> Any:
        """Some models write 0 when they want no tests, or ask for more than one round may write."""
        return min(max(value, 1), 15) if isinstance(value, int) else value


class AIVerdict(AIAnswer):
    result_id: int
    verdict: Verdict
    cause: str = Field(..., min_length=3, max_length=160)
    reason: str = Field(..., min_length=5, max_length=700)
    fix: str = Field(default="", max_length=1000)


class AIVerdicts(AIAnswer):
    failures: list[AIVerdict] = Field(..., max_length=60)


class ScheduleWrite(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    frequency: Literal["hourly", "daily", "weekly", "monthly"]
    hour: int = Field(default=9, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    weekday: int = Field(default=0, ge=0, le=6)
    day: int = Field(default=1, ge=1, le=28)  # every month has these days
    timezone: str = Field(default="UTC", max_length=64)
    is_active: bool = True

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(value)
        except Exception as exc:
            raise ValueError("Unknown time zone.") from exc
        return value


class ScheduleResponse(BaseModel):
    id: int
    project_id: int
    project_name: Optional[str] = None
    name: str
    frequency: str
    hour: int
    minute: int
    weekday: int
    day: int
    timezone: str
    is_active: bool
    next_run_at: datetime
    last_run_at: Optional[datetime] = None
    last_run_ids: list[int] = []
    last_note: Optional[str] = None

    model_config = {"from_attributes": True}
