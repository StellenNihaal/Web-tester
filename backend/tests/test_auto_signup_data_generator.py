import json

from app.schemas.auto_signup import SignupFieldSchema, SignupFormSchema
from app.services.auto_signup_data_generator import AutoSignupDataGenerator
from app.services.test_generator import GeminiAPIError


def _build_full_signup_form() -> SignupFormSchema:
    return SignupFormSchema(
        form_id="signup-form",
        page_url="https://acme.example.test/signup",
        form_action="/api/register",
        http_method="post",
        fields=[
            SignupFieldSchema(name="first_name", field_type="text", label="First Name", required=True, semantic_type="first_name", validation_attributes={"minlength": "2", "maxlength": "20", "pattern": "^[A-Za-zÅÄÖÜüß\\-]+$"}),
            SignupFieldSchema(name="last_name", field_type="text", label="Last Name", required=True, semantic_type="last_name"),
            SignupFieldSchema(name="email", field_type="email", label="Work Email", required=True, semantic_type="email", validation_attributes={"maxlength": "80"}),
            SignupFieldSchema(name="password", field_type="password", label="Password", required=True, semantic_type="password", validation_attributes={"minlength": "10", "maxlength": "32"}),
            SignupFieldSchema(name="confirm_password", field_type="password", label="Confirm Password", required=True, semantic_type="confirm_password"),
            SignupFieldSchema(name="phone", field_type="tel", label="Phone", required=False, semantic_type="phone", validation_attributes={"maxlength": "15"}),
            SignupFieldSchema(name="accept_terms", field_type="checkbox", label="Terms", required=True, semantic_type="terms_and_conditions"),
            SignupFieldSchema(name="referral_note", field_type="text", label="Referral Note", required=False, semantic_type="unknown"),
        ],
    )


def test_positive_and_negative_email_password_and_boundaries() -> None:
    """Covers 1-8: valid/invalid email, valid/weak/mismatched password, required omissions, min/max, phone."""
    form = _build_full_signup_form()
    gen = AutoSignupDataGenerator()
    res = gen.generate(form)

    assert len(res.positive_datasets) >= 2
    pos = res.positive_datasets[0]
    pos_map = {fv.field_name: fv for fv in pos.field_values}

    # 1. Valid email on reserved test domain
    assert pos_map["email"].classification == "valid"
    assert pos_map["email"].value.endswith("@example.test")

    # 3. Valid password satisfies minlength >= 10 & matches confirm_password
    assert len(pos_map["password"].value) >= 10
    assert pos_map["password"].value == pos_map["confirm_password"].value

    # Unique identities across independent positive runs
    res2 = gen.generate(form)
    assert res2.positive_datasets[0].field_values[2].value != pos_map["email"].value

    neg_conds = {(fv.field_name, fv.validation_condition): fv for ds in res.negative_datasets for fv in ds.field_values if fv.classification == "invalid"}

    # 2. Invalid email variants
    assert "@" not in neg_conds[("email", "email_missing_at")].value
    assert neg_conds[("email", "email_missing_domain")].value.endswith("@")
    assert len(neg_conds[("email", "email_too_long")].value) > 80

    # 4. Weak & below-minlength password
    assert neg_conds[("password", "password_weak")].value == "12345"
    assert len(neg_conds[("password", "password_below_minlength")].value) == 9
    assert neg_conds[("password", "password_missing_category")].value.islower()

    # 5. Password mismatch
    assert neg_conds[("confirm_password", "password_mismatch")].value != pos_map["password"].value

    # 6. Required field omissions + unchecked terms
    assert neg_conds[("email", "required_field_empty")].value == ""
    assert neg_conds[("password", "required_field_empty")].value == ""
    assert neg_conds[("first_name", "required_field_empty")].value == ""
    assert neg_conds[("accept_terms", "terms_unchecked")].value is False

    # 7. Min/max length boundaries on first_name
    assert len(neg_conds[("first_name", "below_minlength")].value) == 1
    assert len(neg_conds[("first_name", "exceeds_maxlength")].value) == 25

    # 8. Phone validation (optional phone still gets invalid format/length negative tests, but not required_field_empty)
    assert ("phone", "phone_invalid_chars") in neg_conds
    assert ("phone", "phone_too_short") in neg_conds
    assert ("phone", "phone_too_long") in neg_conds
    assert ("phone", "required_field_empty") not in neg_conds


def test_unicode_optional_missing_email_password_and_unknown_fields() -> None:
    """Covers 9-12: Unicode names, optional fields, forms without email/password, unknown semantic fields, OTP/CAPTCHA."""
    # 9. Unicode name positive dataset
    form = _build_full_signup_form()
    res = AutoSignupDataGenerator().generate(form)
    unicode_ds = next(d for d in res.positive_datasets if d.dataset_id == "AS-POS-02")
    uni_map = {fv.field_name: fv for fv in unicode_ds.field_values}
    assert "Å" in uni_map["first_name"].value
    assert "ü" in uni_map["last_name"].value

    # 11-12. Form without email/password, with unknown required field, numeric bounds, and OTP/CAPTCHA
    minimal_form = SignupFormSchema(
        page_url="https://acme.example.test/onboard",
        has_captcha=True,
        has_otp=True,
        fields=[
            SignupFieldSchema(name="custom_code", field_type="text", label="Workspace Code", required=True, semantic_type="unknown"),
            SignupFieldSchema(name="seats", field_type="number", label="Seats", required=True, semantic_type="unknown", validation_attributes={"min": "2", "max": "10"}),
            SignupFieldSchema(name="otp", field_type="text", label="OTP", required=True, semantic_type="otp"),
        ],
    )
    min_res = AutoSignupDataGenerator().generate(minimal_form)
    pos = min_res.positive_datasets[0]
    pos_map = {fv.field_name: fv for fv in pos.field_values}
    assert pos_map["custom_code"].classification == "valid"
    assert 2 <= int(pos_map["seats"].value) <= 10
    assert pos_map["otp"].classification == "requires_intervention"
    assert pos_map["otp"].value is None
    assert pos.requires_manual_or_test_integration is True

    neg_conds = {(fv.field_name, fv.validation_condition): fv for ds in min_res.negative_datasets for fv in ds.field_values if fv.classification == "invalid"}
    assert ("seats", "below_min") in neg_conds
    assert ("seats", "exceeds_max") in neg_conds


def test_gemini_fallback_malformed_output_and_redaction() -> None:
    """Covers 13-15: Gemini unavailable fallback, malformed/unsafe Gemini output, and sensitive value redaction."""
    form = SignupFormSchema(
        page_url="https://acme.example.test/signup",
        fields=[
            SignupFieldSchema(name="email", field_type="email", required=True, semantic_type="email"),
            SignupFieldSchema(name="password", field_type="password", required=True, semantic_type="password"),
            SignupFieldSchema(name="custom_org_hint", field_type="text", required=True, semantic_type="unknown"),
        ],
    )

    # 13. Gemini unavailable (raises GeminiAPIError) -> deterministic generation succeeds with warning
    class FailingLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            raise GeminiAPIError(503, "Service unavailable")

    res_fail = AutoSignupDataGenerator(llm_client=FailingLLM(), use_ai=True).generate(form)
    assert len(res_fail.positive_datasets) == 1
    assert res_fail.ai_assisted is False
    assert any("deterministic" in w.lower() for w in res_fail.warnings)

    # 14a. Malformed JSON from Gemini -> deterministic fallback
    class MalformedLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            return "{not valid json!!!"

    res_mal = AutoSignupDataGenerator(llm_client=MalformedLLM(), use_ai=True).generate(form)
    assert len(res_mal.positive_datasets) == 1
    assert res_mal.ai_assisted is False

    # 14b. Unsafe code-injection payload from Gemini -> rejected by _scan_for_code_injection, deterministic fallback
    class UnsafeLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps({"suggestions": [{"field_name": "custom_org_hint", "sample_value": "<script>alert(1)</script>"}]})

    res_unsafe = AutoSignupDataGenerator(llm_client=UnsafeLLM(), use_ai=True).generate(form)
    assert res_unsafe.ai_assisted is False
    pos_map = {fv.field_name: fv for fv in res_unsafe.positive_datasets[0].field_values}
    assert "<script>" not in str(pos_map["custom_org_hint"].value)

    # 14c. Valid Gemini JSON suggestion accepted when safe & valid
    class ValidLLM:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps({"suggestions": [{"field_name": "custom_org_hint", "sample_value": "Northwind QA Lab"}]})

    res_ok = AutoSignupDataGenerator(llm_client=ValidLLM(), use_ai=True).generate(form)
    assert res_ok.ai_assisted is True
    ok_map = {fv.field_name: fv for fv in res_ok.positive_datasets[0].field_values}
    assert ok_map["custom_org_hint"].value == "Northwind QA Lab"

    # 15. Sensitive value redaction: generated passwords never appear in redacted summary
    raw_pw = res_ok.positive_datasets[0].field_values[1].value
    redacted_json = json.dumps(res_ok.to_redacted_summary())
    assert raw_pw not in redacted_json
    assert "[REDACTED]" in redacted_json
