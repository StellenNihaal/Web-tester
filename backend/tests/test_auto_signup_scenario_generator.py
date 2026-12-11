import json

from app.schemas.auto_signup import SignupFieldSchema, SignupFormSchema
from app.services.auto_signup_data_generator import AutoSignupDataGenerator
from app.services.auto_signup_scenario_generator import AutoSignupScenarioGenerator
from app.services.test_generator import GeminiAPIError


def _make_rich_form(*, has_captcha: bool = False, has_otp: bool = False, total_steps: int = 1) -> SignupFormSchema:
    return SignupFormSchema(
        form_id="signup-form",
        page_url="https://acme.example.test/signup",
        form_action="/api/register",
        http_method="post",
        total_detected_steps=total_steps,
        has_captcha=has_captcha,
        has_otp=has_otp,
        fields=[
            SignupFieldSchema(name="first_name", field_type="text", label="First Name", required=True, semantic_type="first_name", step_number=1),
            SignupFieldSchema(name="email", field_type="email", label="Email", required=True, semantic_type="email", step_number=1),
            SignupFieldSchema(name="password", field_type="password", label="Password", required=True, semantic_type="password", validation_attributes={"minlength": "10"}, step_number=total_steps),
            SignupFieldSchema(name="confirm_password", field_type="password", label="Confirm Password", required=True, semantic_type="confirm_password", step_number=total_steps),
            SignupFieldSchema(name="phone", field_type="tel", label="Phone", required=False, semantic_type="phone"),
            SignupFieldSchema(name="account_type", field_type="select", label="Account Type", required=True, semantic_type="unknown", options=[{"value": "team", "text": "Team"}, {"value": "ent", "text": "Enterprise"}]),
            SignupFieldSchema(name="team_size", field_type="radio", label="Team Size", required=False, semantic_type="unknown", options=[{"value": "1-10", "text": "1-10"}]),
            SignupFieldSchema(name="accept_terms", field_type="checkbox", label="Terms", required=True, semantic_type="terms_and_conditions"),
            SignupFieldSchema(name="custom_ref", field_type="text", label="Referral", required=False, semantic_type="unknown"),
        ],
    )


def test_positive_negative_isolation_and_redaction() -> None:
    """Covers 1-7, 10-13: positive, negative isolation, dropdown/radio, optional omitted, unknown, isolation, redaction."""
    form = _make_rich_form()
    data_res = AutoSignupDataGenerator().generate(form)
    sc_res = AutoSignupScenarioGenerator().generate(form, data_res)

    assert len(sc_res.positive_scenarios) >= 2
    assert len(sc_res.negative_scenarios) >= 5

    # 1. Positive scenario expectations
    p1 = sc_res.positive_scenarios[0]
    assert p1.outcome_classification == "EXPECTED_SUCCESS"
    assert p1.expected_outcome_detail is not None
    assert p1.expected_outcome_detail.account_creation_expected is True
    assert p1.expected_outcome_detail.submission_expected is True

    # 7. Dropdown & radio conditions recorded on positive scenario
    assert "dropdown_selection_applied" in p1.validation_conditions
    assert "choice_control_selection_applied" in p1.validation_conditions

    # 13. Optional fields omitted scenario exists and omits optional phone/custom_ref/team_size
    opt_sc = next(s for s in sc_res.positive_scenarios if "optional_fields_omitted" in s.validation_conditions)
    assert "phone" not in opt_sc.field_values
    assert "custom_ref" not in opt_sc.field_values
    assert "email" in opt_sc.field_values

    # 2-6. Negative scenarios isolate single invalid conditions
    neg_by_cond = {s.validation_conditions[0]: s for s in sc_res.negative_scenarios if s.validation_conditions}
    assert neg_by_cond["email_missing_at"].outcome_classification == "EXPECTED_VALIDATION_ERROR"
    assert neg_by_cond["email_missing_at"].expected_outcome_detail.relevant_fields == ["email"]
    assert neg_by_cond["email_missing_at"].field_values["password"] == neg_by_cond["email_missing_at"].field_values["confirm_password"]
    assert neg_by_cond["password_mismatch"].expected_outcome_detail.relevant_fields == ["confirm_password"]
    assert neg_by_cond["terms_unchecked"].field_values["accept_terms"] is False
    assert "phone_invalid_chars" in neg_by_cond
    assert "required_field_empty" in neg_by_cond

    # 11. Independent scenario data isolation (mutating one does not mutate another)
    p1_email_before = p1.field_values["email"]
    neg_by_cond["email_missing_at"].field_values["email"] = "mutated@example.test"
    assert p1.field_values["email"] == p1_email_before

    # 12. Sensitive value redaction in summary & scenario dict
    raw_pw = p1.field_values["password"]
    summary_json = json.dumps(sc_res.to_redacted_summary())
    assert raw_pw not in summary_json
    assert "[REDACTED]" in summary_json


def test_multistep_and_captcha_otp_intervention_scenarios() -> None:
    """Covers 8-9: multi-step signup scenario and CAPTCHA/OTP intervention classification."""
    form = _make_rich_form(has_captcha=True, has_otp=True, total_steps=3)
    form.fields.append(SignupFieldSchema(name="otp_code", field_type="text", label="OTP", required=True, semantic_type="otp", step_number=3))

    data_res = AutoSignupDataGenerator().generate(form)
    sc_res = AutoSignupScenarioGenerator().generate(form, data_res)

    p1 = sc_res.positive_scenarios[0]
    assert p1.is_multistep is True
    assert p1.total_steps == 3
    assert p1.requires_manual_or_test_integration is True
    assert p1.outcome_classification == "BLOCKED_REQUIRES_INTERVENTION"
    assert p1.expected_outcome_detail is not None
    assert p1.expected_outcome_detail.account_creation_expected is False
    assert p1.expected_outcome_detail.requires_manual_intervention is True
    assert any("multi-step" in p.lower() for p in p1.execution_prerequisites)


def test_ai_scenario_fallback_and_invalid_ai_rejection() -> None:
    """Covers 14-15: deterministic fallback when Gemini unavailable, and rejection of nonexistent/unsafe AI scenarios."""
    form = _make_rich_form()
    data_res = AutoSignupDataGenerator().generate(form)

    # 14. Gemini unavailable -> deterministic scenarios still generated
    class FailingLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            raise GeminiAPIError(503, "Unavailable")

    res_fail = AutoSignupScenarioGenerator(llm_client=FailingLLM(), use_ai=True).generate(form, data_res)
    assert len(res_fail.positive_scenarios) >= 1
    assert len(res_fail.negative_scenarios) >= 1
    assert any("deterministic" in w.lower() for w in res_fail.warnings)

    # 15a. AI references nonexistent field -> rejected with warning
    class GhostFieldLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps(
                {
                    "scenarios": [
                        {
                            "description": "Test nonexistent SSN field",
                            "target_field": "ssn_number",
                            "field_value": "000",
                            "validation_condition": "ssn_invalid",
                            "category": "negative",
                        },
                        {
                            "description": "Whitespace-only first name",
                            "target_field": "first_name",
                            "field_value": "   ",
                            "validation_condition": "whitespace_only",
                            "category": "negative",
                        },
                    ]
                }
            )

    res_mixed = AutoSignupScenarioGenerator(llm_client=GhostFieldLLM(), use_ai=True).generate(form, data_res)
    assert any("nonexistent field 'ssn_number'" in w for w in res_mixed.warnings)
    assert not any("ssn_number" in s.field_values for s in res_mixed.scenarios)
    assert any(s.scenario_id.startswith("SC-AI-") and s.field_values.get("first_name") == "   " for s in res_mixed.negative_scenarios)

    # 15b. Unsafe code injection in AI output -> rejected completely
    class UnsafeLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps(
                {
                    "scenarios": [
                        {
                            "description": "eval('bad()')",
                            "target_field": "first_name",
                            "field_value": "x",
                            "validation_condition": "unsafe",
                        }
                    ]
                }
            )

    res_unsafe = AutoSignupScenarioGenerator(llm_client=UnsafeLLM(), use_ai=True).generate(form, data_res)
    assert not any(s.scenario_id.startswith("SC-AI-") for s in res_unsafe.scenarios)
