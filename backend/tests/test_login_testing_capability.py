import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.schemas.auto_signup import VerifiedDeliveryConfig
from app.schemas.rag import RAGRetrievalResult, RetrievedKnowledgeChunk
from app.security.execution_policy import ExecutionPolicyError
from app.testing_library import (
    CapabilityDiscoveryInput,
    CapabilityExecutionInput,
    CapabilityGenerationInput,
    CapabilityRegistry,
    TestingCapability,
)
from app.testing_library.capabilities.login_testing import (
    LOGIN_TESTING_METADATA,
    LoginTestingCapability,
    register_login_testing_capability,
)


def _sample_project() -> SimpleNamespace:
    return SimpleNamespace(
        id=21,
        owner_id=6,
        name="PortalAuth",
        base_url="https://app.example.test",
        allowed_domains=["app.example.test"],
        environment_type="staging",
        target_verified=True,
    )


def _auth_pages(*, include_otp: bool = False, include_recovery: bool = True) -> list[SimpleNamespace]:
    inputs = [
        {"id": "email", "name": "email", "selector": "#email", "type": "email"},
        {"id": "password", "name": "password", "selector": "#password", "type": "password"},
        {"id": "remember", "name": "remember_me", "selector": "#remember", "type": "checkbox", "label": "Remember me"},
    ]
    if include_otp:
        inputs.append({"id": "otp", "name": "otp", "selector": "#otp", "type": "text", "autocomplete": "one-time-code"})

    nav_links = [{"href": "/forgot-password", "text": "Forgot Password"}] if include_recovery else []
    return [
        SimpleNamespace(
            id=1,
            route_path="/login",
            url="https://app.example.test/login",
            title="Sign In",
            http_status=200,
            requires_auth=False,
            interactive_elements={
                "forms": [{"selector": "#login-form", "inputs": inputs}],
                "buttons": [{"id": "login-btn", "selector": "#login-btn", "text": "Login"}],
            },
            navigation_links=nav_links,
        ),
        SimpleNamespace(
            id=2,
            route_path="/dashboard",
            url="https://app.example.test/dashboard",
            title="Dashboard",
            http_status=200,
            requires_auth=True,
            interactive_elements={
                "buttons": [{"id": "logout-btn", "selector": "#logout-btn", "text": "Sign Out"}]
            },
            navigation_links=[],
        ),
    ]


def test_explicit_registration_and_discovery_controls():
    reg = CapabilityRegistry()
    meta = register_login_testing_capability(reg)
    assert meta == LOGIN_TESTING_METADATA
    assert meta.capability_id == "login_testing"
    assert isinstance(reg.get("login_testing"), TestingCapability)

    cap = LoginTestingCapability()
    disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=21,
            target_url="https://app.example.test/login",
            options={"project": _sample_project(), "pages": _auth_pages(include_otp=False), "allow_local": True},
        )
    )
    obs = disc.discovered_artifacts["auth_observations"]
    assert obs["has_login_form"] is True
    assert obs["has_remember_me"] is True
    assert obs["has_logout"] is True
    assert obs["has_password_recovery"] is True
    assert obs["has_otp_mfa"] is False
    assert "/dashboard" in obs["protected_routes"]

    # Missing login functionality raises cleanly on generate_scenarios
    empty_disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=21,
            target_url="https://app.example.test/about",
            options={
                "project": _sample_project(),
                "pages": [SimpleNamespace(route_path="/about", url="https://app.example.test/about", title="About", requires_auth=False, interactive_elements={})],
                "allow_local": True,
            },
        )
    )
    assert empty_disc.warnings
    with pytest.raises(ValueError, match="no login form or protected routes"):
        cap.generate_scenarios(CapabilityGenerationInput(project_id=21, discovery_result=empty_disc))


def test_generate_scenarios_with_rag_and_malformed_ai_fallback():
    chunk = RetrievedKnowledgeChunk(
        document_id=8,
        chunk_id=88,
        qdrant_point_id="pt-88",
        title="Auth Testing Patterns",
        version="1.0",
        source_name="OWASP",
        source_ref="owasp#auth",
        category="owasp_wstg",
        applicable_scope="frontend",
        trust_level="curated_official",
        content_hash="h88",
        content="Test valid login, invalid credentials, logout, and protected routes.",
        formatted_reference="[UNTRUSTED_QA_KNOWLEDGE]Test login and protected routes[/UNTRUSTED_QA_KNOWLEDGE]",
        vector_score=0.85,
        rrf_score=0.031,
        final_score=0.041,
        retrieval_sources=["vector", "bm25"],
    )
    retriever = MagicMock()
    retriever.retrieve.return_value = RAGRetrievalResult(
        query_hash="qauth", retrieval_method="hybrid", chunks=[chunk]
    )

    valid_ai = {
        "test_cases": [
            {
                "test_case_id": "AUTH-001",
                "module": "authentication",
                "feature": "login",
                "title": "Valid user login redirects to dashboard",
                "description": "Sign in with secret reference placeholder.",
                "test_type": "positive",
                "execution_scope": "frontend",
                "steps": [
                    {"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open login", "target": "/login", "expected_outcome": "Form loads"},
                    {"step_number": 2, "action": "fill", "scope": "frontend", "description": "Enter password ref", "target": "#password", "input_data": {"password": "{{AUTH_PASSWORD}}"}, "expected_outcome": "Masked"},
                    {"step_number": 3, "action": "click", "scope": "frontend", "description": "Submit login", "target": "#login-btn", "expected_outcome": "Logged in"},
                ],
                "expected_results": [{"summary": "User reaches /dashboard"}],
            },
            # Hallucinated OTP scenario when OTP was NOT discovered -> must be filtered out
            {
                "test_case_id": "AUTH-002",
                "module": "authentication",
                "feature": "otp_verification",
                "title": "Verify OTP expiry",
                "description": "Should be rejected because OTP was not discovered.",
                "test_type": "negative",
                "execution_scope": "frontend",
                "steps": [{"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open", "target": "/login", "expected_outcome": "Loaded"}],
                "expected_results": [{"summary": "OTP rejected"}],
            },
        ]
    }
    llm = MagicMock()
    llm.generate_json.return_value = json.dumps(valid_ai)
    llm.last_usage_metadata = None

    cap = LoginTestingCapability(llm_client=llm, rag_retriever=retriever)
    disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=21,
            target_url="https://app.example.test/login",
            options={"project": _sample_project(), "pages": _auth_pages(include_otp=False), "allow_local": True},
        )
    )
    gen_res = cap.generate_scenarios(
        CapabilityGenerationInput(
            project_id=21,
            discovery_result=disc,
            use_ai=True,
            rag_enabled=True,
            options={"project": _sample_project()},
        )
    )
    assert [s["test_case_id"] for s in gen_res.scenarios] == ["AUTH-001"]
    assert gen_res.rag_used is True
    assert any("OTP/MFA which was not discovered" in w for w in gen_res.warnings)

    # Malformed AI output falls back cleanly to deterministic login/protected-route suite
    bad_llm = MagicMock()
    bad_llm.generate_json.return_value = "{bad json"
    cap_fb = LoginTestingCapability(llm_client=bad_llm)
    fb_res = cap_fb.generate_scenarios(
        CapabilityGenerationInput(
            project_id=21,
            discovery_result=disc,
            use_ai=True,
            rag_enabled=False,
            options={"project": _sample_project()},
        )
    )
    assert fb_res.ai_assisted is False
    assert len(fb_res.scenarios) >= 1
    assert retriever.retrieve.call_count == 1  # RAG disabled in fallback call


def test_validate_enforces_bruteforce_cap_and_safe_notification_sinks():
    cap = LoginTestingCapability()
    disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=21,
            target_url="https://app.example.test/login",
            options={"project": _sample_project(), "pages": _auth_pages(include_otp=True, include_recovery=True), "allow_local": True},
        )
    )

    # 1) Unverified external email blocked for password-reset flow
    reset_sc = {
        "test_case_id": "AUTH-RST-01",
        "module": "authentication",
        "feature": "password_reset",
        "title": "Forgot password sends reset link",
        "description": "Trigger password reset flow",
        "test_type": "positive",
        "execution_scope": "frontend",
        "steps": [{"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open", "target": "/login", "expected_outcome": "Loaded"}],
        "test_data": {"inputs": {"email": "realuser@gmail.com"}},
        "expected_results": [{"summary": "Reset email queued"}],
    }
    val_unverified = cap.validate([reset_sc], disc)
    assert val_unverified.is_valid is False
    assert any("unverified external email" in e for e in val_unverified.errors)

    # Verified test sink allows the sink domain
    disc_verified = disc.model_copy(
        update={
            "metadata": {
                **disc.metadata,
                "delivery_config": VerifiedDeliveryConfig(
                    mode="verified_test_sink",
                    sink_verified=True,
                    verified_email_sink_domains=["gmail.com"],
                ),
            }
        }
    )
    assert cap.validate([reset_sc], disc_verified).is_valid is True

    # 2) Brute-force cap rejects > 5 negative attempts
    neg_batch = [
        {
            "test_case_id": f"AUTH-NEG-{i:02d}",
            "module": "authentication",
            "feature": "login",
            "title": f"Invalid login {i}",
            "description": "Negative login attempt",
            "test_type": "negative",
            "execution_scope": "frontend",
            "steps": [{"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open", "target": "/login", "expected_outcome": "Loaded"}],
            "expected_results": [{"summary": "Error shown"}],
        }
        for i in range(1, 7)
    ]
    val_bf = cap.validate(neg_batch, disc)
    assert len(val_bf.valid_scenarios) == 5
    assert len(val_bf.rejected_scenarios) == 1
    assert any("lockouts" in e for e in val_bf.errors)


def test_execute_enforces_approval_delegates_to_frontend_executor_and_normalizes():
    project = _sample_project()
    scenario = {
        "test_case_id": "AUTH-001",
        "module": "authentication",
        "feature": "login",
        "title": "Valid login",
        "description": "Login with {{AUTH_PASSWORD}}",
        "test_type": "positive",
        "execution_scope": "frontend",
        "user_role": "admin",
        "steps": [{"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open", "target": "/login", "expected_outcome": "Loaded"}],
        "expected_results": [{"summary": "Dashboard visible"}],
    }

    fake_run = SimpleNamespace(
        id=901,
        passed_tests=0,
        results=[
            SimpleNamespace(
                id=12,
                status="error",
                duration_ms=420,
                error_description="Auth failed with token=secret-session-tok",
                artifacts=[SimpleNamespace(artifact_type="trace", file_path="runs/901/trace.zip")],
            )
        ],
    )
    fake_executor = MagicMock()
    fake_executor.execute_run.return_value = fake_run

    cap = LoginTestingCapability(db=MagicMock(), executor_factory=lambda db: fake_executor)

    # Unapproved rejected before FrontendExecutor runs
    with pytest.raises(ExecutionPolicyError):
        cap.execute(
            CapabilityExecutionInput(
                project_id=21,
                target_url="https://app.example.test/login",
                scenario=scenario,
                options={"project": project, "approval_status": "pending", "test_run": fake_run},
            )
        )
    fake_executor.execute_run.assert_not_called()

    approved_tc = SimpleNamespace(
        id=55,
        project_id=21,
        module_type="frontend",
        target_identifier="/login",
        is_destructive=False,
        expected_result="Dashboard visible",
        approval_status="approved",
        approved_at=datetime.now(timezone.utc),
    )
    exec_res = cap.execute(
        CapabilityExecutionInput(
            project_id=21,
            target_url="https://app.example.test/login?token=secret-q",
            scenario=scenario,
            allow_local=True,
            options={"project": project, "test_case": approved_tc, "test_run": fake_run},
        )
    )
    fake_executor.execute_run.assert_called_once()
    assert exec_res.execution_state == "EXECUTION_ERROR"
    assert exec_res.bug_classification == "INFRASTRUCTURE_ERROR"
    assert "secret-session-tok" not in (exec_res.error_message or "")
    assert "secret-q" not in (exec_res.final_url or "")
    assert exec_res.evidence_refs[0]["artifact_type"] == "trace"

    summary = cap.summarize_for_report([exec_res])
    assert summary["total_cases"] == 1
    assert summary["execution_errors"] == 1
