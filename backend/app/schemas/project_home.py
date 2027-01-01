from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class LastResults(BaseModel):
    run_ids: list[int]
    passed: int
    failed: int
    blocked: int
    finished_at: Optional[datetime] = None


class LoginState(BaseModel):
    """Whether the saved website login works, as far as is known. Never the login itself."""

    profile_id: int
    name: str
    state: Literal["ok", "failed", "unknown"]
    message: Optional[str] = None
    checked_at: Optional[datetime] = None


class Output(BaseModel):
    kind: Literal["brief", "report", "code", "seo"]
    id: int
    title: str
    module: Optional[Literal["frontend", "backend"]] = None
    created_at: datetime


class DocumentResponse(BaseModel):
    id: int
    kind: Literal["requirement", "brief"]
    name: str
    chars: int
    cut: bool
    created_at: datetime


class DocumentText(DocumentResponse):
    text: str


class FileResponseItem(BaseModel):
    name: str
    size_bytes: int
    note: Optional[str] = None  # what the file is, for the AI that writes the tests


class FileNote(BaseModel):
    note: str = Field(default="", max_length=200)


class LatestCounts(BaseModel):
    """The tests by their newest result."""

    passed: int = 0
    failed: int = 0
    blocked: int = 0


class ProjectListFacts(BaseModel):
    """What the list of all projects shows about one project, besides the project itself."""

    project_id: int
    latest: LatestCounts
    last_activity: datetime
    has_api: bool  # an API address or a description of the API is saved, or there are API tests
    github_action: bool  # a GitHub workflow has a key to start its tests
    creator: str  # the name, or the first part of the email address
    is_shared: bool  # somebody else's project
    may_delete: bool


class ProjectOverview(BaseModel):
    """What the project page and the sidebar show, in one answer."""

    project_id: int
    may_share: bool  # the owner and admins; members cannot share or delete the project
    pages: int
    endpoints: int
    tests: int
    approved_tests: int
    runs: int
    schedules: int
    last_results: Optional[LastResults] = None
    latest: LatestCounts = LatestCounts()
    login: Optional[LoginState] = None
    crawl_job_id: Optional[int] = None  # the newest finished exploration
    code_source: Optional[str] = None  # name of the newest code that was read
    environments: int = 1
    # Whether a workflow on GitHub can start tests: no key, a key that was never used, or one that was.
    github: Literal["none", "key", "connected"] = "none"
    documents: list[DocumentResponse] = []
    test_files: list[FileResponseItem] = []
    outputs: list[Output] = []


class LatestResult(BaseModel):
    """How a test ended the last time it ran."""

    test_case_id: int
    run_id: int
    status: Literal["passed", "failed", "error", "skipped"]
    executed_at: datetime
    result_id: int
    cause: Optional[str] = None  # in a few words, when it did not pass; the same words for the same cause
    at_login: bool = False  # it stopped because the website did not let it in
    change: Optional[Literal["broke", "recovered"]] = None  # passed before and does not now; or the other way round


class NoteSection(BaseModel):
    title: str
    items: list[str]  # may hold `code` and **bold**
    by_ai: bool = False  # an explanation of the AI; the others are facts from the pages


class ExplorationNotes(BaseModel):
    """What the newest exploration found, in words."""

    explored_at: datetime
    pages: int
    behind_login: int
    has_explanation: bool = False  # the AI has explained the website
    sections: list[NoteSection]


class ActivityItem(BaseModel):
    id: int
    text: str
    who: str
    action: str
    entity_type: str
    entity_id: Optional[int] = None
    created_at: datetime


class MemberAdd(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)


class MemberResponse(BaseModel):
    user_id: int
    email: str
    name: Optional[str] = None
    is_owner: bool


class GitHubImport(BaseModel):
    address: str = Field(..., min_length=5, max_length=500)


class GitHubImported(BaseModel):
    upload_id: str
    size_bytes: int
    source_name: str


