import json
import logging
import re
import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from app.config import settings
from app.schemas.auto_signup import (
    AutoSignupDataGenerationResult,
    AutoSignupScenario,
    GeneratedFieldValue,
    SignupFieldSchema,
    SignupFormSchema,
    SignupTestDataSet,
)
from app.security.redaction import redact_sensitive_data
from app.services.test_generator import GeminiAPIError, GeminiClient, LLMClientProtocol
from app.services.test_validator import TestValidationError, _scan_for_code_injection, parse_json_output

logger = logging.getLogger(__name__)

_RESERVED_TEST_EMAIL_DOMAIN = "example.test"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class _AISuggestedField(BaseModel):
    field_name: str = Field(..., min_length=1)
    semantic_type: Optional[str] = None
    sample_value: Any = None
    edge_case_value: Any = None
    edge_case_reason: Optional[str] = None


class _AISuggestionPayload(BaseModel):
    suggestions: list[_AISuggestedField] = Field(default_factory=list)


_AI_DATA_SYSTEM_PROMPT = """You are a QA test-data assistant for WebTester AI.
Given a discovered signup form schema, return ONLY valid JSON with realistic, synthetic, non-personal test data suggestions.
Rules:
- Never include real personal data, real emails, real phone numbers, or executable code/scripts.
- Use reserved test domain 'example.test' for any email addresses.
- Output JSON matching: {"suggestions": [{"field_name": "...", "semantic_type": "...", "sample_value": "...", "edge_case_value": "...", "edge_case_reason": "..."}]}
"""


def _safe_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _extract_constraints(field: SignupFieldSchema) -> dict[str, Any]:
    attrs = field.validation_attributes or {}
    return {
        "required": bool(field.required or attrs.get("required")),
        "minlength": _safe_int(attrs.get("minlength")),
        "maxlength": _safe_int(attrs.get("maxlength")),
        "min": _safe_float(attrs.get("min")),
        "max": _safe_float(attrs.get("max")),
        "pattern": str(attrs["pattern"]) if attrs.get("pattern") else None,
        "field_type": str(field.field_type or "text").lower(),
        "options": list(field.options or []),
    }


def _fit_length(text: str, minlen: int | None, maxlen: int | None, pad_char: str = "a") -> str:
    out = text
    if minlen is not None and len(out) < minlen:
        out = out + (pad_char * (minlen - len(out)))
    if maxlen is not None and maxlen > 0 and len(out) > maxlen:
        out = out[:maxlen]
    return out


class AutoSignupDataGenerator:
    """Hybrid deterministic + Gemini-assisted test-data generator for Auto Signup forms."""

    def __init__(
        self,
        llm_client: LLMClientProtocol | None = None,
        *,
        test_email_domain: str = _RESERVED_TEST_EMAIL_DOMAIN,
        use_ai: bool = False,
        rag_retriever: Any | None = None,
        rag_enabled: bool | None = None,
        db: Any | None = None,
        project_id: int | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.test_email_domain = (test_email_domain or _RESERVED_TEST_EMAIL_DOMAIN).strip().lstrip("@")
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

    def _fetch_ai_suggestions(
        self, form: SignupFormSchema
    ) -> tuple[dict[str, _AISuggestedField], list[str], Any | None]:
        """Optionally query Gemini for ambiguous field interpretation and synthetic data; never fails generation."""
        client = self._get_llm_client()
        if client is None:
            return {}, [], None

        compact_fields = [
            {
                "name": f.name,
                "field_type": f.field_type,
                "label": f.label,
                "placeholder": f.placeholder,
                "required": f.required,
                "semantic_type": f.semantic_type,
                "validation_attributes": f.validation_attributes,
            }
            for f in form.fields
            if f.field_type != "hidden" and f.semantic_type not in ("password", "confirm_password", "otp", "captcha")
        ]
        if not compact_fields:
            return {}, [], None

        from app.services.prompt_templates import (
            format_retrieved_qa_knowledge,
            retrieve_rag_context_safe,
        )

        rag_query = (
            "signup form validation test data "
            + " ".join(str(f.semantic_type or f.field_type or "") for f in form.fields[:15])
        ).strip()
        rag_result = retrieve_rag_context_safe(
            query=rag_query,
            scope="auto_signup",
            consumer_type="auto_signup_data",
            db=self.db,
            project_id=self.project_id,
            rag_retriever=self.rag_retriever,
            rag_enabled=self.rag_enabled,
            embedding_client=client,
        )

        observations_json = json.dumps(
            {
                "page_url": form.page_url,
                "test_email_domain": self.test_email_domain,
                "fields": compact_fields,
            }
        )
        knowledge_block = format_retrieved_qa_knowledge(
            rag_result.chunks if rag_result else None
        )
        if knowledge_block:
            user_prompt = (
                "ACTUAL_WEBSITE_OBSERVATIONS (ONLY authorized source of discovered signup fields):\n"
                f"{observations_json}\n\n{knowledge_block}"
            )
        else:
            user_prompt = observations_json

        try:
            raw = client.generate_json(_AI_DATA_SYSTEM_PROMPT, user_prompt)
            payload = parse_json_output(raw)
            _scan_for_code_injection(payload)
            validated = _AISuggestionPayload.model_validate(payload)
            return {item.field_name: item for item in validated.suggestions}, [], rag_result
        except (GeminiAPIError, TestValidationError, ValidationError, ValueError, Exception) as exc:
            safe_msg = str(redact_sensitive_data(str(exc)))
            logger.warning("AutoSignup Gemini data suggestion fallback triggered: %s", safe_msg)
            return {}, [f"AI test-data suggestion unavailable; used deterministic rules ({safe_msg})."], rag_result

    @staticmethod
    def validate_value_against_constraints(
        field: SignupFieldSchema, value: Any
    ) -> tuple[bool, str | None]:
        """Validate a generated value against discovered field constraints."""
        c = _extract_constraints(field)
        if field.semantic_type in ("otp", "captcha"):
            return True, None
        if c["required"] and (value is None or value == "" or value is False):
            return False, "Required field is empty or unchecked."
        if value is None or value == "":
            return True, None

        if isinstance(value, str):
            if c["minlength"] is not None and len(value) < c["minlength"]:
                return False, f"Value length {len(value)} is below minlength {c['minlength']}."
            if c["maxlength"] is not None and len(value) > c["maxlength"]:
                return False, f"Value length {len(value)} exceeds maxlength {c['maxlength']}."
            if field.semantic_type == "email" and not _EMAIL_RE.match(value):
                return False, "Value does not match email format."
            if c["pattern"]:
                try:
                    if not re.fullmatch(c["pattern"], value):
                        return False, f"Value does not match pattern '{c['pattern']}'."
                except re.error:
                    pass

        if c["field_type"] == "number":
            num = _safe_float(value)
            if num is None:
                return False, "Value is not numeric."
            if c["min"] is not None and num < c["min"]:
                return False, f"Value {num} is below min {c['min']}."
            if c["max"] is not None and num > c["max"]:
                return False, f"Value {num} exceeds max {c['max']}."

        return True, None

    def _build_valid_password(self, constraints: dict[str, Any]) -> str:
        minlen = constraints.get("minlength") or 10
        maxlen = constraints.get("maxlength")
        base = "QaTest!9aZ2x"
        if maxlen is not None and maxlen > 0 and len(base) > maxlen:
            base = base[:maxlen]
        if len(base) < minlen:
            base = base + ("7" * (minlen - len(base)))
        return base

    def _build_valid_phone(self, constraints: dict[str, Any]) -> str:
        minlen = constraints.get("minlength")
        maxlen = constraints.get("maxlength")
        digits = "5550100199"
        if minlen is not None and len(digits) < minlen:
            digits = digits + ("1" * (minlen - len(digits)))
        if maxlen is not None and maxlen > 0 and len(digits) > maxlen:
            digits = digits[:maxlen]
        return digits

    def _build_valid_email(self, tag: str, constraints: dict[str, Any]) -> str:
        maxlen = constraints.get("maxlength")
        candidate = f"qa+{tag}@{self.test_email_domain}"
        if maxlen is not None and maxlen > 0 and len(candidate) > maxlen:
            local_budget = max(1, maxlen - len(self.test_email_domain) - 1)
            candidate = f"{('qa' + tag)[:local_budget]}@{self.test_email_domain}"[:maxlen]
        return candidate

    def _generate_valid_value(
        self,
        field: SignupFieldSchema,
        run_tag: str,
        *,
        shared_password: str | None = None,
        unicode_name: bool = False,
        ai_suggestions: dict[str, _AISuggestedField] | None = None,
    ) -> GeneratedFieldValue:
        fname = field.name or f"field_{field.semantic_type}"
        c = _extract_constraints(field)
        sem = field.semantic_type

        if sem in ("otp", "captcha"):
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=None,
                classification="requires_intervention",
                reason=f"{sem.upper()} requires an authorized test integration or manual intervention (never bypassed).",
                validation_condition=f"{sem}_intervention_required",
                is_sensitive=(sem == "otp"),
            )

        if c["field_type"] == "hidden":
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=None,
                classification="valid",
                reason="Hidden field preserved as server-supplied.",
                is_sensitive=False,
            )

        if sem == "terms_and_conditions" or (c["field_type"] == "checkbox" and not c["options"]):
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=True,
                classification="valid",
                reason="Consent/checkbox checked for positive signup.",
                validation_condition="required_consent_accepted" if c["required"] else None,
            )

        if c["field_type"] in ("select", "radio", "combobox", "listbox") or c["options"]:
            valid_opts = [o.get("value") for o in c["options"] if o.get("value")]
            chosen = valid_opts[0] if valid_opts else "option_1"
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=chosen,
                classification="valid",
                reason="Selected valid discovered option.",
            )

        if sem == "password":
            pw = shared_password or self._build_valid_password(c)
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=pw,
                classification="valid",
                reason="Generated synthetic password satisfying discovered constraints.",
                validation_condition="password_policy_satisfied",
                is_sensitive=True,
            )

        if sem == "confirm_password":
            pw = shared_password or self._build_valid_password(c)
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=pw,
                classification="valid",
                reason="Matched generated password for confirmation.",
                validation_condition="confirm_password_matches",
                is_sensitive=True,
            )

        if sem == "email":
            val = self._build_valid_email(run_tag, c)
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated unique synthetic test email on reserved test domain.",
                validation_condition="valid_email_format",
            )

        if sem == "username":
            val = _fit_length(f"qa_user_{run_tag}", c["minlength"], c["maxlength"], "1")
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated unique synthetic username.",
            )

        if sem == "phone":
            val = self._build_valid_phone(c)
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated synthetic test phone number.",
            )

        if sem == "first_name":
            raw = "Åsa" if unicode_name else "Alex"
            val = _fit_length(raw, c["minlength"], c["maxlength"])
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated synthetic first name." + (" (Unicode)" if unicode_name else ""),
            )

        if sem == "last_name":
            raw = "Lindqvist-Müller" if unicode_name else "Tester"
            val = _fit_length(raw, c["minlength"], c["maxlength"])
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated synthetic last name." + (" (Unicode)" if unicode_name else ""),
            )

        if sem == "name":
            raw = "Åsa Lindqvist-Müller" if unicode_name else "Alex Tester"
            val = _fit_length(raw, c["minlength"], c["maxlength"])
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated synthetic full name." + (" (Unicode)" if unicode_name else ""),
            )

        if sem == "organization":
            val = _fit_length(f"QA Workspace {run_tag}", c["minlength"], c["maxlength"])
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated synthetic organization name.",
            )

        if sem == "tenant":
            val = _fit_length(f"qa-tenant-{run_tag}", c["minlength"], c["maxlength"], "1")
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=val,
                classification="valid",
                reason="Generated synthetic tenant identifier.",
            )

        # Unknown or generic field: try validated AI suggestion first if present
        if ai_suggestions and fname in ai_suggestions:
            cand = ai_suggestions[fname].sample_value
            if cand is not None:
                ok, _ = self.validate_value_against_constraints(field, cand)
                if ok:
                    return GeneratedFieldValue(
                        field_name=fname,
                        semantic_type=sem,
                        value=cand,
                        classification="valid",
                        reason="AI-suggested synthetic value validated against discovered constraints.",
                    )

        if c["field_type"] == "number":
            min_v = c["min"] if c["min"] is not None else 1
            max_v = c["max"] if c["max"] is not None else max(min_v, 10)
            num_val = int(min_v) if min_v == int(min_v) else min_v
            if num_val > max_v:
                num_val = int(max_v)
            return GeneratedFieldValue(
                field_name=fname,
                semantic_type=sem,
                value=str(num_val),
                classification="valid",
                reason="Generated numeric value within discovered bounds.",
            )

        val = _fit_length(f"qa_val_{run_tag}", c["minlength"], c["maxlength"])
        return GeneratedFieldValue(
            field_name=fname,
            semantic_type=sem,
            value=val,
            classification="valid",
            reason="Generated synthetic value for generic/unknown field.",
        )

    def _build_positive_dataset(
        self,
        form: SignupFormSchema,
        dataset_id: str,
        description: str,
        *,
        unicode_name: bool = False,
        ai_suggestions: dict[str, _AISuggestedField] | None = None,
    ) -> SignupTestDataSet:
        run_tag = uuid.uuid4().hex[:8]
        # Compute shared password for password + confirm_password pairing
        pw_fields = [f for f in form.fields if f.semantic_type == "password"]
        shared_pw = (
            self._build_valid_password(_extract_constraints(pw_fields[0]))
            if pw_fields
            else None
        )

        values: list[GeneratedFieldValue] = []
        interventions: list[str] = []
        for f in form.fields:
            if f.field_type == "hidden":
                continue
            fv = self._generate_valid_value(
                f,
                run_tag,
                shared_password=shared_pw,
                unicode_name=unicode_name,
                ai_suggestions=ai_suggestions,
            )
            values.append(fv)
            if fv.classification == "requires_intervention":
                interventions.append(fv.reason)

        if form.has_captcha and not any("CAPTCHA" in r for r in interventions):
            interventions.append("Form has CAPTCHA; requires authorized test integration or manual intervention.")
        if form.has_otp and not any("OTP" in r for r in interventions):
            interventions.append("Form has OTP; requires authorized test integration or manual intervention.")

        return SignupTestDataSet(
            dataset_id=dataset_id,
            category="positive",
            description=description,
            expected_outcome=(
                "Signup submission reaches verification/CAPTCHA/OTP gate without validation errors"
                if interventions
                else "Signup succeeds and proceeds without validation errors"
            ),
            field_values=values,
            validation_conditions=["no_validation_errors_on_submit"],
            requires_manual_or_test_integration=bool(interventions),
            intervention_reasons=interventions,
        )

    def _make_negative_variant(
        self,
        base_positive: SignupTestDataSet,
        target_field: SignupFieldSchema,
        *,
        dataset_id: str,
        bad_value: Any,
        description: str,
        expected_outcome: str,
        reason: str,
        condition: str,
        is_sensitive: bool = False,
    ) -> SignupTestDataSet:
        target_name = target_field.name or f"field_{target_field.semantic_type}"
        new_values: list[GeneratedFieldValue] = []
        for fv in base_positive.field_values:
            if fv.field_name == target_name:
                new_values.append(
                    GeneratedFieldValue(
                        field_name=target_name,
                        semantic_type=target_field.semantic_type,
                        value=bad_value,
                        classification="invalid",
                        reason=reason,
                        validation_condition=condition,
                        is_sensitive=is_sensitive or fv.is_sensitive,
                    )
                )
            else:
                new_values.append(fv.model_copy())

        return SignupTestDataSet(
            dataset_id=dataset_id,
            category="negative",
            description=description,
            expected_outcome=expected_outcome,
            field_values=new_values,
            validation_conditions=[condition],
            requires_manual_or_test_integration=base_positive.requires_manual_or_test_integration,
            intervention_reasons=list(base_positive.intervention_reasons),
        )

    def generate(self, form: SignupFormSchema) -> AutoSignupDataGenerationResult:
        """Generate validated positive and negative test data sets and AutoSignupScenario objects."""
        ai_suggestions, warnings, rag_result = self._fetch_ai_suggestions(form)
        ai_used = bool(ai_suggestions)

        positive_datasets: list[SignupTestDataSet] = []
        pos_primary = self._build_positive_dataset(
            form,
            "AS-POS-01",
            "Valid signup with unique synthetic identity",
            ai_suggestions=ai_suggestions,
        )
        positive_datasets.append(pos_primary)

        if any(f.semantic_type in ("name", "first_name", "last_name") for f in form.fields):
            positive_datasets.append(
                self._build_positive_dataset(
                    form,
                    "AS-POS-02",
                    "Valid signup with Unicode name characters",
                    unicode_name=True,
                    ai_suggestions=ai_suggestions,
                )
            )

        negative_datasets: list[SignupTestDataSet] = []
        neg_idx = 1

        def _next_neg_id() -> str:
            nonlocal neg_idx
            val = f"AS-NEG-{neg_idx:02d}"
            neg_idx += 1
            return val

        for f in form.fields:
            if f.field_type == "hidden" or f.semantic_type in ("otp", "captcha"):
                continue
            c = _extract_constraints(f)
            fname = f.name or f"field_{f.semantic_type}"
            sem = f.semantic_type

            if sem == "email":
                for bad_val, desc, cond in (
                    ("invalid-email.example.test", f"Email '{fname}' missing @ symbol", "email_missing_at"),
                    ("qa_user@", f"Email '{fname}' missing domain", "email_missing_domain"),
                    ("qa@@example..test", f"Email '{fname}' invalid structure", "email_invalid_structure"),
                    ("a" * ((c["maxlength"] or 255) + 10) + f"@{self.test_email_domain}", f"Email '{fname}' exceeds maximum length", "email_too_long"),
                ):
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value=bad_val,
                            description=desc,
                            expected_outcome=f"Validation error displayed for '{fname}'",
                            reason=desc,
                            condition=cond,
                        )
                    )
                if c["required"]:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="",
                            description=f"Required email '{fname}' left empty",
                            expected_outcome=f"Required validation error displayed for '{fname}'",
                            reason="Empty required email",
                            condition="required_field_empty",
                        )
                    )

            elif sem == "password":
                if c["required"]:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="",
                            description=f"Required password '{fname}' left empty",
                            expected_outcome=f"Required validation error displayed for '{fname}'",
                            reason="Empty required password",
                            condition="required_field_empty",
                            is_sensitive=True,
                        )
                    )
                negative_datasets.append(
                    self._make_negative_variant(
                        pos_primary,
                        f,
                        dataset_id=_next_neg_id(),
                        bad_value="12345",
                        description=f"Weak password submitted for '{fname}'",
                        expected_outcome=f"Password strength or minimum length error for '{fname}'",
                        reason="Weak numeric-only short password",
                        condition="password_weak",
                        is_sensitive=True,
                    )
                )
                if c["minlength"] and c["minlength"] > 1:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="A" * (c["minlength"] - 1),
                            description=f"Password '{fname}' below minlength ({c['minlength']})",
                            expected_outcome=f"Minimum length validation error for '{fname}'",
                            reason=f"Length below discovered minlength={c['minlength']}",
                            condition="password_below_minlength",
                            is_sensitive=True,
                        )
                    )
                negative_datasets.append(
                    self._make_negative_variant(
                        pos_primary,
                        f,
                        dataset_id=_next_neg_id(),
                        bad_value="lowercaseonlypassword",
                        description=f"Password '{fname}' missing uppercase/number/symbol category",
                        expected_outcome=f"Password complexity validation error for '{fname}'",
                        reason="Lowercase-only password missing required character categories",
                        condition="password_missing_category",
                        is_sensitive=True,
                    )
                )

            elif sem == "confirm_password":
                negative_datasets.append(
                    self._make_negative_variant(
                        pos_primary,
                        f,
                        dataset_id=_next_neg_id(),
                        bad_value="MismatchPass!999",
                        description=f"Password confirmation '{fname}' does not match password",
                        expected_outcome="Password mismatch error displayed",
                        reason="Intentional password mismatch",
                        condition="password_mismatch",
                        is_sensitive=True,
                    )
                )

            elif sem == "phone":
                for bad_val, desc, cond in (
                    ("not-a-phone", f"Phone '{fname}' contains invalid non-numeric characters", "phone_invalid_chars"),
                    ("12", f"Phone '{fname}' is too short", "phone_too_short"),
                    ("9" * ((c["maxlength"] or 20) + 10), f"Phone '{fname}' is too long", "phone_too_long"),
                ):
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value=bad_val,
                            description=desc,
                            expected_outcome=f"Phone validation error displayed for '{fname}'",
                            reason=desc,
                            condition=cond,
                        )
                    )
                if c["required"]:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="",
                            description=f"Required phone '{fname}' left empty",
                            expected_outcome=f"Required validation error displayed for '{fname}'",
                            reason="Empty required phone",
                            condition="required_field_empty",
                        )
                    )

            elif sem == "terms_and_conditions":
                if c["required"]:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value=False,
                            description=f"Required terms and conditions '{fname}' left unchecked",
                            expected_outcome="Consent required error displayed",
                            reason="Unchecked required terms and conditions",
                            condition="terms_unchecked",
                        )
                    )

            else:
                # Name, username, organization, tenant, generic/unknown fields
                if c["required"]:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="",
                            description=f"Required field '{fname}' left empty",
                            expected_outcome=f"Required validation error displayed for '{fname}'",
                            reason=f"Empty required {sem} field",
                            condition="required_field_empty",
                        )
                    )
                if c["maxlength"] is not None and c["maxlength"] > 0:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="X" * (c["maxlength"] + 5),
                            description=f"Field '{fname}' exceeds maxlength ({c['maxlength']})",
                            expected_outcome=f"Length validation error displayed for '{fname}'",
                            reason=f"Length exceeds discovered maxlength={c['maxlength']}",
                            condition="exceeds_maxlength",
                        )
                    )
                elif sem in ("name", "first_name", "last_name"):
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="A" * 260,
                            description=f"Name field '{fname}' excessively long",
                            expected_outcome=f"Validation error or truncation for '{fname}'",
                            reason="Excessively long name boundary test",
                            condition="name_too_long",
                        )
                    )
                if c["minlength"] is not None and c["minlength"] > 1:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="a" * (c["minlength"] - 1),
                            description=f"Field '{fname}' below minlength ({c['minlength']})",
                            expected_outcome=f"Minimum length error displayed for '{fname}'",
                            reason=f"Length below discovered minlength={c['minlength']}",
                            condition="below_minlength",
                        )
                    )
                if c["pattern"]:
                    negative_datasets.append(
                        self._make_negative_variant(
                            pos_primary,
                            f,
                            dataset_id=_next_neg_id(),
                            bad_value="Invalid!@#123",
                            description=f"Field '{fname}' violates documented pattern",
                            expected_outcome=f"Pattern validation error displayed for '{fname}'",
                            reason=f"Violates pattern '{c['pattern']}'",
                            condition="pattern_mismatch",
                        )
                    )
                if c["field_type"] == "number":
                    if c["min"] is not None:
                        negative_datasets.append(
                            self._make_negative_variant(
                                pos_primary,
                                f,
                                dataset_id=_next_neg_id(),
                                bad_value=str(c["min"] - 1),
                                description=f"Numeric field '{fname}' below min ({c['min']})",
                                expected_outcome=f"Minimum value error displayed for '{fname}'",
                                reason=f"Below discovered min={c['min']}",
                                condition="below_min",
                            )
                        )
                    if c["max"] is not None:
                        negative_datasets.append(
                            self._make_negative_variant(
                                pos_primary,
                                f,
                                dataset_id=_next_neg_id(),
                                bad_value=str(c["max"] + 1),
                                description=f"Numeric field '{fname}' exceeds max ({c['max']})",
                                expected_outcome=f"Maximum value error displayed for '{fname}'",
                                reason=f"Exceeds discovered max={c['max']}",
                                condition="exceeds_max",
                            )
                        )

        scenarios: list[AutoSignupScenario] = []
        for ds in [*positive_datasets, *negative_datasets]:
            scenarios.append(
                AutoSignupScenario(
                    scenario_id=ds.dataset_id,
                    category=ds.category,
                    description=ds.description,
                    expected_outcome=ds.expected_outcome,
                    field_values={fv.field_name: fv.value for fv in ds.field_values},
                    validation_conditions=list(ds.validation_conditions),
                )
            )

        from app.services.prompt_templates import build_rag_attribution_metadata

        rag_meta = build_rag_attribution_metadata(rag_result)
        return AutoSignupDataGenerationResult(
            form_id=form.form_id,
            page_url=form.page_url,
            positive_datasets=positive_datasets,
            negative_datasets=negative_datasets,
            scenarios=scenarios,
            ai_assisted=ai_used,
            warnings=warnings,
            rag_used=rag_meta["rag_used"],
            rag_retrieval_method=rag_meta["rag_retrieval_method"],
            rag_attribution=rag_meta["rag_attribution"],
            rag_confidence=rag_meta["rag_confidence"],
            assumptions=rag_meta["assumptions"],
        )
