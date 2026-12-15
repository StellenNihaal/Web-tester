import copy
import json
import logging
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from app.config import settings
from app.schemas.auto_signup import (
    AutoSignupDataGenerationResult,
    AutoSignupScenario,
    AutoSignupScenarioGenerationResult,
    ScenarioExpectedOutcome,
    ScenarioOutcomeClassification,
    SignupFormSchema,
    SignupTestDataSet,
)
from app.security.redaction import redact_sensitive_data
from app.services.test_generator import GeminiAPIError, GeminiClient, LLMClientProtocol
from app.services.test_validator import TestValidationError, _scan_for_code_injection, parse_json_output

logger = logging.getLogger(__name__)


class _AIScenarioItem(BaseModel):
    description: str = Field(..., min_length=1)
    target_field: str = Field(..., min_length=1)
    field_value: Any = ""
    validation_condition: str = Field(..., min_length=1)
    category: Literal["negative", "positive"] = "negative"


class _AIScenarioPayload(BaseModel):
    scenarios: list[_AIScenarioItem] = Field(default_factory=list)


_AI_SCENARIO_SYSTEM_PROMPT = """You are a QA scenario designer for WebTester AI Auto Signup.
Given a discovered signup form schema, suggest additional edge-case scenarios ONLY for fields that exist in the schema.
Rules:
- Never reference fields not present in the schema.
- Never include executable code, scripts, or bypass instructions.
- Output JSON matching: {"scenarios": [{"description": "...", "target_field": "...", "field_value": "...", "validation_condition": "...", "category": "negative"}]}
"""


class AutoSignupScenarioGenerator:
    """Converts discovered SignupFormSchema and SignupTestDataSets into isolated AutoSignupScenario objects."""

    def __init__(
        self,
        llm_client: LLMClientProtocol | None = None,
        *,
        use_ai: bool = False,
        rag_retriever: Any | None = None,
        rag_enabled: bool | None = None,
        db: Any | None = None,
        project_id: int | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.use_ai = use_ai
        self.rag_retriever = rag_retriever
        self.rag_enabled = rag_enabled
        self.db = db
        self.project_id = project_id

    def _get_llm_client(self) -> LLMClientProtocol | None:
        if self.llm_client is not None:
            return self.llm_client
        if self.use_ai and settings.GEMINI_API_KEY:
            return GeminiClient()
        return None

    @staticmethod
    def _sensitive_field_names(form: SignupFormSchema) -> list[str]:
        names: list[str] = []
        for f in form.fields:
            fname = f.name or f.label or ""
            if not fname:
                continue
            if f.semantic_type in ("password", "confirm_password", "otp") or any(
                k in fname.lower() for k in ("password", "otp", "secret", "token")
            ):
                names.append(fname)
        return list(dict.fromkeys(names))

    @staticmethod
    def _base_prerequisites(form: SignupFormSchema) -> list[str]:
        prereqs = [f"Navigate to authorized signup page: {form.page_url}"]
        if form.total_detected_steps > 1:
            prereqs.append(f"Complete multi-step wizard across {form.total_detected_steps} steps")
        if form.has_captcha:
            prereqs.append("Requires authorized CAPTCHA test integration or manual intervention")
        if form.has_otp:
            prereqs.append("Requires authorized OTP test integration or manual intervention")
        return prereqs

    @staticmethod
    def _build_field_values_map(ds: SignupTestDataSet) -> dict[str, Any]:
        return {fv.field_name: copy.deepcopy(fv.value) for fv in ds.field_values}

    def _convert_positive_dataset(
        self,
        form: SignupFormSchema,
        ds: SignupTestDataSet,
        scenario_id: str,
        *,
        description_override: str | None = None,
        field_values_override: dict[str, Any] | None = None,
        extra_conditions: list[str] | None = None,
    ) -> AutoSignupScenario:
        needs_intervention = bool(ds.requires_manual_or_test_integration or form.has_captcha or form.has_otp)
        classification: ScenarioOutcomeClassification = (
            "BLOCKED_REQUIRES_INTERVENTION" if needs_intervention else "EXPECTED_SUCCESS"
        )
        summary = (
            "Submission blocked at CAPTCHA/OTP gate awaiting authorized test integration or manual intervention"
            if needs_intervention
            else ds.expected_outcome
        )
        outcome_detail = ScenarioExpectedOutcome(
            classification=classification,
            submission_expected=True,
            validation_expected=False,
            account_creation_expected=not needs_intervention,
            redirect_expected=not needs_intervention,
            relevant_fields=[fv.field_name for fv in ds.field_values],
            requires_manual_intervention=needs_intervention,
            summary=summary,
        )
        conditions = list(ds.validation_conditions)
        for cond in extra_conditions or []:
            if cond not in conditions:
                conditions.append(cond)

        return AutoSignupScenario(
            scenario_id=scenario_id,
            category="positive",
            description=description_override or ds.description,
            dataset_id=ds.dataset_id,
            expected_outcome=summary,
            outcome_classification=classification,
            expected_outcome_detail=outcome_detail,
            field_values=copy.deepcopy(field_values_override if field_values_override is not None else self._build_field_values_map(ds)),
            validation_conditions=conditions,
            execution_prerequisites=self._base_prerequisites(form),
            requires_manual_or_test_integration=needs_intervention,
            is_multistep=form.total_detected_steps > 1,
            total_steps=form.total_detected_steps,
            sensitive_fields=self._sensitive_field_names(form),
        )

    def _convert_negative_dataset(
        self,
        form: SignupFormSchema,
        ds: SignupTestDataSet,
        scenario_id: str,
    ) -> AutoSignupScenario:
        invalid_fields = [fv.field_name for fv in ds.field_values if fv.classification == "invalid"]
        classification: ScenarioOutcomeClassification = "EXPECTED_VALIDATION_ERROR"
        outcome_detail = ScenarioExpectedOutcome(
            classification=classification,
            submission_expected=False,
            validation_expected=True,
            account_creation_expected=False,
            redirect_expected=False,
            relevant_fields=invalid_fields,
            requires_manual_intervention=False,
            summary=ds.expected_outcome,
        )
        return AutoSignupScenario(
            scenario_id=scenario_id,
            category="negative",
            description=ds.description,
            dataset_id=ds.dataset_id,
            expected_outcome=ds.expected_outcome,
            outcome_classification=classification,
            expected_outcome_detail=outcome_detail,
            field_values=self._build_field_values_map(ds),
            validation_conditions=list(ds.validation_conditions),
            execution_prerequisites=self._base_prerequisites(form),
            requires_manual_or_test_integration=bool(ds.requires_manual_or_test_integration or form.has_captcha or form.has_otp),
            is_multistep=form.total_detected_steps > 1,
            total_steps=form.total_detected_steps,
            sensitive_fields=self._sensitive_field_names(form),
        )

    def _fetch_ai_edge_scenarios(
        self,
        form: SignupFormSchema,
        base_positive: SignupTestDataSet,
        start_idx: int,
    ) -> tuple[list[AutoSignupScenario], list[str], Any | None]:
        client = self._get_llm_client()
        if client is None:
            return [], [], None

        known_fields = {f.name: f for f in form.fields if f.name and f.field_type != "hidden"}
        if not known_fields:
            return [], [], None

        from app.services.prompt_templates import (
            format_retrieved_qa_knowledge,
            retrieve_rag_context_safe,
        )

        rag_query = (
            "signup scenarios boundary validation consent multistep "
            + " ".join(str(f.semantic_type or f.field_type or "") for f in known_fields.values())
        ).strip()
        rag_result = retrieve_rag_context_safe(
            query=rag_query,
            scope="auto_signup",
            consumer_type="auto_signup_scenario",
            db=self.db,
            project_id=self.project_id,
            rag_retriever=self.rag_retriever,
            rag_enabled=self.rag_enabled,
            embedding_client=client,
        )

        observations_json = json.dumps(
            {
                "page_url": form.page_url,
                "fields": [
                    {
                        "name": f.name,
                        "field_type": f.field_type,
                        "semantic_type": f.semantic_type,
                        "required": f.required,
                        "label": f.label,
                    }
                    for f in known_fields.values()
                ],
            }
        )
        knowledge_block = format_retrieved_qa_knowledge(
            rag_result.chunks if rag_result else None
        )
        if knowledge_block:
            prompt = (
                "ACTUAL_WEBSITE_OBSERVATIONS (ONLY authorized source of discovered signup fields):\n"
                f"{observations_json}\n\n{knowledge_block}"
            )
        else:
            prompt = observations_json

        try:
            raw = client.generate_json(_AI_SCENARIO_SYSTEM_PROMPT, prompt)
            payload = parse_json_output(raw)
            _scan_for_code_injection(payload)
            validated = _AIScenarioPayload.model_validate(payload)
        except (GeminiAPIError, TestValidationError, ValidationError, ValueError, Exception) as exc:
            safe_msg = str(redact_sensitive_data(str(exc)))
            logger.warning("AutoSignup AI scenario fallback triggered: %s", safe_msg)
            return [], [f"AI scenario suggestion unavailable; using deterministic coverage ({safe_msg})."], rag_result

        accepted: list[AutoSignupScenario] = []
        warnings: list[str] = []
        base_map = self._build_field_values_map(base_positive)
        idx = start_idx

        for item in validated.scenarios[:5]:
            if item.target_field not in known_fields:
                warnings.append(
                    f"Rejected AI scenario referencing nonexistent field '{item.target_field}'."
                )
                continue
            target_schema = known_fields[item.target_field]
            if target_schema.semantic_type in ("otp", "captcha"):
                warnings.append(
                    f"Rejected AI scenario targeting restricted '{target_schema.semantic_type}' field."
                )
                continue

            fv_map = copy.deepcopy(base_map)
            fv_map[item.target_field] = item.field_value
            idx += 1
            sid = f"SC-AI-{idx:02d}"
            needs_intervention = bool(form.has_captcha or form.has_otp)
            if item.category == "positive":
                cls_val: ScenarioOutcomeClassification = (
                    "BLOCKED_REQUIRES_INTERVENTION" if needs_intervention else "EXPECTED_SUCCESS"
                )
                sub_exp, val_exp, acct_exp = True, False, not needs_intervention
            else:
                cls_val = "EXPECTED_VALIDATION_ERROR"
                sub_exp, val_exp, acct_exp = False, True, False

            accepted.append(
                AutoSignupScenario(
                    scenario_id=sid,
                    category=item.category,
                    description=item.description,
                    dataset_id=base_positive.dataset_id,
                    expected_outcome=f"Validation or expected behavior for '{item.target_field}'",
                    outcome_classification=cls_val,
                    expected_outcome_detail=ScenarioExpectedOutcome(
                        classification=cls_val,
                        submission_expected=sub_exp,
                        validation_expected=val_exp,
                        account_creation_expected=acct_exp,
                        redirect_expected=acct_exp,
                        relevant_fields=[item.target_field],
                        requires_manual_intervention=needs_intervention and item.category == "positive",
                        summary=f"AI-assisted edge scenario for '{item.target_field}'",
                    ),
                    field_values=fv_map,
                    validation_conditions=[item.validation_condition],
                    execution_prerequisites=self._base_prerequisites(form),
                    requires_manual_or_test_integration=needs_intervention,
                    is_multistep=form.total_detected_steps > 1,
                    total_steps=form.total_detected_steps,
                    sensitive_fields=self._sensitive_field_names(form),
                )
            )
        return accepted, warnings, rag_result

    def generate(
        self,
        form: SignupFormSchema,
        data_result: AutoSignupDataGenerationResult,
    ) -> AutoSignupScenarioGenerationResult:
        """Generate isolated positive and negative AutoSignupScenario objects from form + data."""
        positive_scenarios: list[AutoSignupScenario] = []
        negative_scenarios: list[AutoSignupScenario] = []
        warnings = list(data_result.warnings)

        pos_idx = 1
        for ds in data_result.positive_datasets:
            sid = f"SC-POS-{pos_idx:02d}"
            pos_idx += 1
            extra: list[str] = []
            if any(f.field_type in ("select", "combobox", "listbox") for f in form.fields):
                extra.append("dropdown_selection_applied")
            if any(f.field_type in ("radio", "checkbox") for f in form.fields):
                extra.append("choice_control_selection_applied")
            if form.total_detected_steps > 1:
                extra.append(f"multistep_flow_{form.total_detected_steps}_steps")
            positive_scenarios.append(
                self._convert_positive_dataset(form, ds, sid, extra_conditions=extra)
            )

        # Positive scenario with optional fields omitted (only when optional visible fields exist)
        if data_result.positive_datasets:
            base_pos = data_result.positive_datasets[0]
            optional_names = {
                f.name
                for f in form.fields
                if f.name
                and not f.required
                and f.field_type != "hidden"
                and f.semantic_type not in ("otp", "captcha", "terms_and_conditions")
            }
            if optional_names:
                omitted_map = {
                    k: v
                    for k, v in self._build_field_values_map(base_pos).items()
                    if k not in optional_names
                }
                sid = f"SC-POS-{pos_idx:02d}"
                pos_idx += 1
                positive_scenarios.append(
                    self._convert_positive_dataset(
                        form,
                        base_pos,
                        sid,
                        description_override="Valid signup with optional fields omitted",
                        field_values_override=omitted_map,
                        extra_conditions=["optional_fields_omitted"],
                    )
                )

        neg_idx = 1
        covered_missing_select: set[str] = set()
        for ds in data_result.negative_datasets:
            sid = f"SC-NEG-{neg_idx:02d}"
            neg_idx += 1
            sc = self._convert_negative_dataset(form, ds, sid)
            negative_scenarios.append(sc)
            for fv in ds.field_values:
                if fv.classification == "invalid" and fv.validation_condition == "required_field_empty":
                    covered_missing_select.add(fv.field_name)

        # Ensure required dropdown/combobox missing-selection negative scenario if not already present
        if data_result.positive_datasets:
            base_pos = data_result.positive_datasets[0]
            for f in form.fields:
                if (
                    f.name
                    and f.required
                    and f.field_type in ("select", "combobox", "listbox")
                    and f.name not in covered_missing_select
                ):
                    fv_map = self._build_field_values_map(base_pos)
                    fv_map[f.name] = ""
                    sid = f"SC-NEG-{neg_idx:02d}"
                    neg_idx += 1
                    negative_scenarios.append(
                        AutoSignupScenario(
                            scenario_id=sid,
                            category="negative",
                            description=f"Required dropdown '{f.name}' left unselected",
                            dataset_id=base_pos.dataset_id,
                            expected_outcome=f"Validation error displayed for unselected '{f.name}'",
                            outcome_classification="EXPECTED_VALIDATION_ERROR",
                            expected_outcome_detail=ScenarioExpectedOutcome(
                                classification="EXPECTED_VALIDATION_ERROR",
                                submission_expected=False,
                                validation_expected=True,
                                account_creation_expected=False,
                                redirect_expected=False,
                                relevant_fields=[f.name],
                                requires_manual_intervention=False,
                                summary=f"Required dropdown '{f.name}' unselected",
                            ),
                            field_values=fv_map,
                            validation_conditions=["required_dropdown_unselected"],
                            execution_prerequisites=self._base_prerequisites(form),
                            requires_manual_or_test_integration=bool(form.has_captcha or form.has_otp),
                            is_multistep=form.total_detected_steps > 1,
                            total_steps=form.total_detected_steps,
                            sensitive_fields=self._sensitive_field_names(form),
                        )
                    )

        ai_used = False
        rag_result = None
        if data_result.positive_datasets:
            ai_scenarios, ai_warnings, rag_result = self._fetch_ai_edge_scenarios(
                form, data_result.positive_datasets[0], neg_idx
            )
            warnings.extend(ai_warnings)
            if ai_scenarios:
                ai_used = True
                for s in ai_scenarios:
                    if s.category == "positive":
                        positive_scenarios.append(s)
                    else:
                        negative_scenarios.append(s)

        from app.services.prompt_templates import build_rag_attribution_metadata

        rag_meta = build_rag_attribution_metadata(rag_result)
        all_scenarios = [*positive_scenarios, *negative_scenarios]
        return AutoSignupScenarioGenerationResult(
            form_id=form.form_id,
            page_url=form.page_url,
            positive_scenarios=positive_scenarios,
            negative_scenarios=negative_scenarios,
            scenarios=all_scenarios,
            ai_assisted=ai_used or data_result.ai_assisted,
            warnings=warnings,
            rag_used=rag_meta["rag_used"] or data_result.rag_used,
            rag_retrieval_method=rag_meta["rag_retrieval_method"] or data_result.rag_retrieval_method,
            rag_attribution=rag_meta["rag_attribution"] or list(data_result.rag_attribution),
            rag_confidence=rag_meta["rag_confidence"] if rag_meta["rag_confidence"] is not None else data_result.rag_confidence,
            assumptions=rag_meta["assumptions"] or list(data_result.assumptions),
        )
