from typing import Any, Literal, Optional, Protocol, runtime_checkable

from pydantic import BaseModel, Field, field_validator

from app.security.redaction import redact_sensitive_data, redact_url

CapabilityModuleType = Literal["frontend", "backend", "combined"]
CapabilityRAGScope = Literal["frontend", "backend", "auto_signup", "both"]

CapabilityExecutionState = Literal[
    "QUEUED",
    "RUNNING",
    "COMPLETED",
    "CANCELLED",
    "EXECUTION_ERROR",
]
CapabilityFunctionalOutcome = Literal[
    "PASSED",
    "PASSED_WITH_WARNINGS",
    "FAILED",
    "INCONCLUSIVE",
]
CapabilityBugClassification = Literal[
    "CONFIRMED_BUG",
    "POTENTIAL_BUG",
    "BLOCKED",
    "INFRASTRUCTURE_ERROR",
    "TEST_DEFINITION_ERROR",
    "INCONCLUSIVE",
]


class CapabilityMetadata(BaseModel):
    """Descriptive capability metadata.

    Advisory only: never replaces runtime project-ownership, execution-policy,
    target-validation, or destructive-action authorization checks.
    """

    capability_id: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,63}$")
    display_name: str = Field(..., min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    module_type: CapabilityModuleType
    rag_scope: CapabilityRAGScope = "both"
    requires_approval: bool = True
    supports_destructive: bool = False
    supports_background_job: bool = True
    tags: list[str] = Field(default_factory=list)


class CapabilityDiscoveryInput(BaseModel):
    """Sanitized input for capability target discovery (no raw credentials)."""

    project_id: int = Field(..., ge=1)
    target_url: str = Field(..., min_length=1, max_length=1024)
    auth_profile_id: Optional[int] = Field(default=None, ge=1)
    auth_summary: Optional[dict[str, Any]] = None
    max_depth: int = Field(default=2, ge=0, le=5)
    max_pages: int = Field(default=20, ge=1, le=200)
    timeout_ms: int = Field(default=30000, ge=1000, le=120000)
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("auth_summary")
    @classmethod
    def _redact_auth_summary(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return redact_sensitive_data(v) if v is not None else None


class CapabilityDiscoveryResult(BaseModel):
    """Structured discovery output for a capability."""

    capability_id: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,63}$")
    project_id: int = Field(..., ge=1)
    target_url: str = Field(..., min_length=1, max_length=1024)
    discovered_artifacts: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CapabilityGenerationInput(BaseModel):
    """Input for capability scenario and dataset generation."""

    project_id: int = Field(..., ge=1)
    discovery_result: CapabilityDiscoveryResult
    max_cases: int = Field(default=10, ge=1, le=50)
    focus: Optional[str] = Field(default=None, max_length=255)
    use_ai: bool = False
    rag_enabled: Optional[bool] = None
    auth_summary: Optional[dict[str, Any]] = None
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("auth_summary")
    @classmethod
    def _redact_auth_summary(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return redact_sensitive_data(v) if v is not None else None


class CapabilityGenerationResult(BaseModel):
    """Generated scenarios, datasets, and RAG attribution metadata."""

    capability_id: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,63}$")
    project_id: int = Field(..., ge=1)
    scenarios: list[dict[str, Any]] = Field(default_factory=list)
    datasets: list[dict[str, Any]] = Field(default_factory=list)
    ai_assisted: bool = False
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def to_redacted_summary(self) -> dict[str, Any]:
        """Return a log/report-safe summary with sensitive values redacted."""
        return {
            "capability_id": self.capability_id,
            "project_id": self.project_id,
            "scenario_count": len(self.scenarios),
            "dataset_count": len(self.datasets),
            "scenarios": redact_sensitive_data(self.scenarios),
            "datasets": redact_sensitive_data(self.datasets),
            "ai_assisted": self.ai_assisted,
            "rag_used": self.rag_used,
            "rag_retrieval_method": self.rag_retrieval_method,
            "rag_attribution": redact_sensitive_data(self.rag_attribution),
            "rag_confidence": self.rag_confidence,
            "assumptions": list(self.assumptions),
            "warnings": redact_sensitive_data(self.warnings),
        }


class CapabilityValidationResult(BaseModel):
    """Validation outcome separating grounded scenarios from rejected ones."""

    capability_id: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,63}$")
    is_valid: bool
    valid_scenarios: list[dict[str, Any]] = Field(default_factory=list)
    rejected_scenarios: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CapabilityExecutionInput(BaseModel):
    """Input for synchronous execution of a single validated capability scenario."""

    project_id: int = Field(..., ge=1)
    target_url: str = Field(..., min_length=1, max_length=1024)
    scenario: dict[str, Any]
    discovery_result: Optional[CapabilityDiscoveryResult] = None
    auth_profile_id: Optional[int] = Field(default=None, ge=1)
    approval_reference: Optional[dict[str, Any]] = None
    browser: Literal["chromium", "firefox", "webkit"] = "chromium"
    viewport_width: int = Field(default=1920, ge=320, le=3840)
    viewport_height: int = Field(default=1080, ge=240, le=2160)
    allow_local: bool = False
    confirm_destructive: bool = False
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("approval_reference")
    @classmethod
    def _redact_approval_reference(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return redact_sensitive_data(v) if v is not None else None


class CapabilityExecutionResult(BaseModel):
    """Normalized execution outcome emitted by a capability."""

    capability_id: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,63}$")
    scenario_id: str = Field(..., min_length=1, max_length=128)
    execution_state: CapabilityExecutionState
    functional_outcome: CapabilityFunctionalOutcome
    bug_classification: Optional[CapabilityBugClassification] = None
    expected_outcome: Optional[str] = None
    actual_outcome: Optional[str] = None
    duration_ms: int = Field(default=0, ge=0)
    final_url: Optional[str] = None
    error_message: Optional[str] = None
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)

    def to_redacted_summary(self) -> dict[str, Any]:
        """Return a log/report-safe execution summary with URLs and secrets redacted."""
        return {
            "capability_id": self.capability_id,
            "scenario_id": self.scenario_id,
            "execution_state": self.execution_state,
            "functional_outcome": self.functional_outcome,
            "bug_classification": self.bug_classification,
            "expected_outcome": redact_sensitive_data(self.expected_outcome),
            "actual_outcome": redact_sensitive_data(self.actual_outcome),
            "duration_ms": self.duration_ms,
            "final_url": redact_url(self.final_url) if self.final_url else None,
            "error_message": redact_sensitive_data(self.error_message),
            "evidence_refs": redact_sensitive_data(self.evidence_refs),
            "details": redact_sensitive_data(self.details),
        }


@runtime_checkable
class TestingCapability(Protocol):
    """Synchronous capability contract aligned with Playwright sync, SQLAlchemy, and Celery workers."""

    @property
    def metadata(self) -> CapabilityMetadata: ...

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult: ...

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult: ...

    def validate(
        self,
        scenarios: list[dict[str, Any]],
        discovery_result: CapabilityDiscoveryResult,
    ) -> CapabilityValidationResult: ...

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult: ...

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]: ...
