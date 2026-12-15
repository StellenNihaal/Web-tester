from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

SignupSemanticType = Literal[
    "name",
    "first_name",
    "last_name",
    "email",
    "username",
    "password",
    "confirm_password",
    "phone",
    "organization",
    "tenant",
    "terms_and_conditions",
    "otp",
    "captcha",
    "unknown",
]


class TenantRedirectInfo(BaseModel):
    """Structured tenant-aware redirect metadata extracted from navigation."""

    original_url: str = Field(..., min_length=1)
    final_url: str = Field(..., min_length=1)
    root_domain: str = Field(..., min_length=1)
    tenant_id: Optional[str] = None
    redirect_chain: list[str] = Field(default_factory=list)


class SignupFieldSchema(BaseModel):
    """Structured representation of a discovered signup form control."""

    name: Optional[str] = None
    field_type: str = Field(..., min_length=1)
    label: Optional[str] = None
    placeholder: Optional[str] = None
    required: bool = False
    visible: bool = True
    enabled: bool = True
    options: list[dict[str, Any]] = Field(default_factory=list)
    validation_attributes: dict[str, Any] = Field(default_factory=dict)
    locators: list[dict[str, str]] = Field(default_factory=list)
    semantic_type: SignupSemanticType = "unknown"
    step_number: int = Field(default=1, ge=1)
    conditional: bool = False
    group_name: Optional[str] = None


class SignupFormSchema(BaseModel):
    """Structured schema for a discovered single-step or multi-step signup form."""

    form_id: Optional[str] = None
    page_url: str = Field(..., min_length=1)
    form_action: Optional[str] = None
    http_method: str = "get"
    fields: list[SignupFieldSchema] = Field(default_factory=list)
    submit_button: Optional[dict[str, Any]] = None
    form_step: int = Field(default=1, ge=1)
    total_detected_steps: int = Field(default=1, ge=1)
    has_captcha: bool = False
    has_otp: bool = False
    captcha_indicators: list[str] = Field(default_factory=list)
    otp_indicators: list[str] = Field(default_factory=list)
    discovery_warnings: list[str] = Field(default_factory=list)


ScenarioOutcomeClassification = Literal[
    "EXPECTED_SUCCESS",
    "EXPECTED_VALIDATION_ERROR",
    "EXPECTED_DUPLICATE_REJECTION",
    "BLOCKED_REQUIRES_INTERVENTION",
    "EXPECTED_NO_SUBMISSION",
    "INCONCLUSIVE",
]


class ScenarioExpectedOutcome(BaseModel):
    """Structured expected behavior for an Auto Signup scenario."""

    classification: ScenarioOutcomeClassification
    submission_expected: bool
    validation_expected: bool
    account_creation_expected: bool
    redirect_expected: bool = False
    relevant_fields: list[str] = Field(default_factory=list)
    requires_manual_intervention: bool = False
    summary: str = Field(..., min_length=1)


class AutoSignupScenario(BaseModel):
    """Structured positive or negative Auto Signup test scenario."""

    scenario_id: str = Field(..., min_length=1)
    category: Literal["positive", "negative"]
    description: str = Field(..., min_length=1)
    dataset_id: Optional[str] = None
    expected_outcome: str = Field(..., min_length=1)
    outcome_classification: ScenarioOutcomeClassification = "EXPECTED_SUCCESS"
    expected_outcome_detail: Optional[ScenarioExpectedOutcome] = None
    field_values: dict[str, Any] = Field(default_factory=dict)
    validation_conditions: list[str] = Field(default_factory=list)
    execution_prerequisites: list[str] = Field(default_factory=list)
    requires_manual_or_test_integration: bool = False
    is_multistep: bool = False
    total_steps: int = Field(default=1, ge=1)
    sensitive_fields: list[str] = Field(default_factory=list)

    def to_redacted_dict(self) -> dict[str, Any]:
        """Return a log/report-safe dict with sensitive field values masked."""
        redacted_fields = {}
        sensitive_set = set(self.sensitive_fields)
        for k, v in self.field_values.items():
            low = k.lower()
            if (
                k in sensitive_set
                or "password" in low
                or "otp" in low
                or "secret" in low
                or "token" in low
            ) and v is not None:
                redacted_fields[k] = "[REDACTED]"
            else:
                redacted_fields[k] = v
        data = self.model_dump()
        data["field_values"] = redacted_fields
        return data


class VerifiedDeliveryConfig(BaseModel):
    """Explicit email/SMS delivery policy for Auto Signup execution."""

    mode: Literal["non_delivery", "verified_test_sink", "explicitly_authorized_delivery"] = "non_delivery"
    verified_email_sink_domains: list[str] = Field(default_factory=list)
    verified_sms_sink_numbers: list[str] = Field(default_factory=list)
    sink_verified: bool = False
    allow_real_delivery: bool = False
    explicit_delivery_authorized_by: Optional[str] = None


class AutoSignupBatchApproval(BaseModel):
    """Scoped batch authorization record for AUTOMATIC Auto Signup execution."""

    batch_id: str = Field(..., min_length=1)
    project_id: int = Field(..., ge=1)
    requested_by_user_id: int = Field(..., ge=1)
    target_domain: str = Field(..., min_length=1)
    authorized_tenant_subdomains: list[str] = Field(default_factory=list)
    approved_at: datetime
    expires_at: Optional[datetime] = None
    approved_scenario_ids: list[str] = Field(default_factory=list)
    environment_type: str = "staging"


class GeneratedFieldValue(BaseModel):
    """Single generated field value with classification and constraint metadata."""

    field_name: str = Field(..., min_length=1)
    semantic_type: SignupSemanticType = "unknown"
    value: Any = None
    classification: Literal["valid", "invalid", "requires_intervention"]
    reason: str = Field(..., min_length=1)
    validation_condition: Optional[str] = None
    is_sensitive: bool = False

    def redacted_dump(self) -> dict[str, Any]:
        """Return a dict safe for logs and reports with sensitive values masked."""
        data = self.model_dump()
        if self.is_sensitive or self.semantic_type in ("password", "confirm_password", "otp"):
            if data.get("value") is not None:
                data["value"] = "[REDACTED]"
        return data


class SignupTestDataSet(BaseModel):
    """Complete positive or negative test data set for a signup form."""

    dataset_id: str = Field(..., min_length=1)
    category: Literal["positive", "negative"]
    description: str = Field(..., min_length=1)
    expected_outcome: str = Field(..., min_length=1)
    field_values: list[GeneratedFieldValue] = Field(default_factory=list)
    validation_conditions: list[str] = Field(default_factory=list)
    requires_manual_or_test_integration: bool = False
    intervention_reasons: list[str] = Field(default_factory=list)

    def to_redacted_dict(self) -> dict[str, Any]:
        """Return a log/report-safe representation without plaintext passwords or secrets."""
        return {
            "dataset_id": self.dataset_id,
            "category": self.category,
            "description": self.description,
            "expected_outcome": self.expected_outcome,
            "field_values": [fv.redacted_dump() for fv in self.field_values],
            "validation_conditions": list(self.validation_conditions),
            "requires_manual_or_test_integration": self.requires_manual_or_test_integration,
            "intervention_reasons": list(self.intervention_reasons),
        }


class AutoSignupDataGenerationResult(BaseModel):
    """Aggregated positive and negative test data sets and scenarios for a signup form."""

    form_id: Optional[str] = None
    page_url: str = Field(..., min_length=1)
    positive_datasets: list[SignupTestDataSet] = Field(default_factory=list)
    negative_datasets: list[SignupTestDataSet] = Field(default_factory=list)
    scenarios: list[AutoSignupScenario] = Field(default_factory=list)
    ai_assisted: bool = False
    warnings: list[str] = Field(default_factory=list)
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)

    def to_redacted_summary(self) -> dict[str, Any]:
        """Return a report-safe summary with all sensitive values redacted."""
        return {
            "form_id": self.form_id,
            "page_url": self.page_url,
            "positive_datasets": [d.to_redacted_dict() for d in self.positive_datasets],
            "negative_datasets": [d.to_redacted_dict() for d in self.negative_datasets],
            "ai_assisted": self.ai_assisted,
            "warnings": list(self.warnings),
            "rag_used": self.rag_used,
            "rag_retrieval_method": self.rag_retrieval_method,
            "rag_attribution": list(self.rag_attribution),
            "rag_confidence": self.rag_confidence,
            "assumptions": list(self.assumptions),
        }


class AutoSignupScenarioGenerationResult(BaseModel):
    """Validated result of Auto Signup scenario generation."""

    form_id: Optional[str] = None
    page_url: str = Field(..., min_length=1)
    positive_scenarios: list[AutoSignupScenario] = Field(default_factory=list)
    negative_scenarios: list[AutoSignupScenario] = Field(default_factory=list)
    scenarios: list[AutoSignupScenario] = Field(default_factory=list)
    ai_assisted: bool = False
    warnings: list[str] = Field(default_factory=list)
    rag_used: bool = False
    rag_retrieval_method: Optional[str] = None
    rag_attribution: list[dict[str, Any]] = Field(default_factory=list)
    rag_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)

    def to_redacted_summary(self) -> dict[str, Any]:
        """Return a log/report-safe summary with sensitive field values redacted."""
        return {
            "form_id": self.form_id,
            "page_url": self.page_url,
            "positive_scenarios": [s.to_redacted_dict() for s in self.positive_scenarios],
            "negative_scenarios": [s.to_redacted_dict() for s in self.negative_scenarios],
            "ai_assisted": self.ai_assisted,
            "warnings": list(self.warnings),
            "rag_used": self.rag_used,
            "rag_retrieval_method": self.rag_retrieval_method,
            "rag_attribution": list(self.rag_attribution),
            "rag_confidence": self.rag_confidence,
            "assumptions": list(self.assumptions),
        }


class AutoSignupValidationErrorItem(BaseModel):
    """Structured validation message captured from HTML5, UI, or server response."""

    field: Optional[str] = None
    message: str = Field(..., min_length=1)
    source: Literal["html5", "ui", "server"] = "ui"


class AutoSignupExecutionResult(BaseModel):
    """Structured outcome and evidence summary for one executed Auto Signup scenario."""

    scenario_id: str = Field(..., min_length=1)
    dataset_id: Optional[str] = None
    execution_state: Literal["COMPLETED", "EXECUTION_ERROR", "CANCELLED"]
    functional_outcome: Literal["PASSED", "FAILED", "PASSED_WITH_WARNINGS", "INCONCLUSIVE"]
    outcome_classification: ScenarioOutcomeClassification
    expected_outcome: str = Field(..., min_length=1)
    actual_outcome: str = Field(..., min_length=1)
    submission_attempted: bool = False
    account_creation_confirmed: Literal["confirmed", "not_confirmed", "unknown"] = "not_confirmed"
    validation_errors: list[AutoSignupValidationErrorItem] = Field(default_factory=list)
    affected_fields: list[str] = Field(default_factory=list)
    final_url: Optional[str] = None
    page_title: Optional[str] = None
    redirect_info: Optional[TenantRedirectInfo] = None
    intervention_required: bool = False
    intervention_type: Optional[Literal["captcha", "otp", "captcha_and_otp"]] = None
    console_summary: dict[str, Any] = Field(default_factory=dict)
    network_summary: dict[str, Any] = Field(default_factory=dict)
    request_correlation_ids: list[str] = Field(default_factory=list)
    evidence_references: list[dict[str, Any]] = Field(default_factory=list)
    execution_history: list[dict[str, Any]] = Field(default_factory=list)
    started_at: datetime
    finished_at: datetime
    error_details: Optional[str] = None
