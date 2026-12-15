from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.schemas.auto_signup import SignupFieldSchema, SignupFormSchema
from app.schemas.rag import RAGRetrievalResult, RetrievedKnowledgeChunk
from app.testing_library import (
    CapabilityDiscoveryResult,
    CapabilityMetadata,
    CapabilityOrchestrationRequest,
    CapabilityOrchestrator,
    CapabilityRegistry,
    TestingCapability,
)
from app.testing_library.capabilities import (
    register_api_testing_capability,
    register_auto_signup_capability,
    register_form_testing_capability,
    register_login_testing_capability,
    register_security_testing_capability,
)


def _sample_project() -> SimpleNamespace:
    return SimpleNamespace(
        id=10,
        owner_id=1,
        name="UnifiedApp",
        base_url="https://app.example.test",
        api_base_url="https://api.example.test",
        allowed_domains=["app.example.test", "api.example.test"],
        environment_type="staging",
        target_verified=False,
    )


def _sample_pages() -> list[dict]:
    return [
        {
            "route_path": "/signup",
            "url": "https://app.example.test/signup?token=secret-url-tok",
            "title": "Sign Up",
            "requires_auth": False,
            "interactive_elements": {
                "forms": [
                    {
                        "id": "signup-form",
                        "selector": "#signup-form",
                        "inputs": [
                            {"id": "su-email", "name": "email", "selector": "#su-email", "type": "email"},
                            {"id": "su-pw", "name": "password", "selector": "#su-pw", "type": "password"},
                        ],
                    }
                ]
            },
        },
        {
            "route_path": "/login",
            "url": "https://app.example.test/login",
            "title": "Login",
            "requires_auth": False,
            "interactive_elements": {
                "forms": [
                    {
                        "id": "login-form",
                        "selector": "#login-form",
                        "inputs": [
                            {"id": "email", "name": "email", "selector": "#email", "type": "email"},
                            {"id": "password", "name": "password", "selector": "#password", "type": "password"},
                        ],
                    }
                ],
                "buttons": [{"id": "login-btn", "selector": "#login-btn", "text": "Sign In"}],
            },
            "navigation_links": [],
        },
    ]


def _sample_endpoints() -> list[dict]:
    return [
        {
            "id": 1,
            "source": "openapi",
            "method": "GET",
            "path": "/api/v1/profile",
            "full_url": "https://api.example.test/api/v1/profile",
            "summary": "Get user profile",
            "auth_required": True,
            "is_destructive": False,
        }
    ]


def _build_full_registry(*, rag_retriever=None) -> CapabilityRegistry:
    reg = CapabilityRegistry()
    signup_form = SignupFormSchema(
        page_url="https://app.example.test/signup",
        form_id="signup-form",
        fields=[
            SignupFieldSchema(name="email", field_type="email", semantic_type="email", required=True),
            SignupFieldSchema(name="password", field_type="password", semantic_type="password", required=True),
        ],
    )
    register_auto_signup_capability(
        reg,
        discover_fn=lambda page, **kw: signup_form,
        rag_retriever=rag_retriever,
    )

    api_gen_svc = MagicMock()
    api_gen_svc.generate_backend_tests.return_value = [
        SimpleNamespace(
            id=1,
            title="[BE-001] Profile requires auth",
            description="Verify GET /api/v1/profile",
            category="security",
            severity="high",
            is_destructive=False,
            expected_result="401 returned",
            approval_status="pending",
            structured_definition={
                "test_case_id": "BE-001",
                "priority": "P1",
                "request": {"method": "GET", "path": "/api/v1/profile"},
                "assertions": {"expected_status_codes": [401]},
                "rag_metadata": {"rag_used": bool(rag_retriever), "rag_retrieval_method": "hybrid", "rag_confidence": 0.8},
            },
        )
    ]
    register_api_testing_capability(
        reg,
        db=MagicMock(),
        generator_service_factory=lambda db, **kw: api_gen_svc,
    )

    form_gen_svc = MagicMock()
    form_gen_svc.generate_frontend_tests.return_value = [
        SimpleNamespace(
            id=2,
            title="[FE-001] Login form validation",
            description="Verify /login form",
            category="validation",
            severity="medium",
            is_destructive=False,
            target_identifier="/login",
            expected_result="Validation shown",
            approval_status="pending",
            structured_definition={
                "test_case_id": "FE-001",
                "priority": "P1",
                "start_url": "/login",
                "steps": [{"action": "navigate", "url": "/login"}],
                "checks": {},
            },
        )
    ]
    register_form_testing_capability(
        reg,
        db=MagicMock(),
        generator_service_factory=lambda db, **kw: form_gen_svc,
    )

    register_login_testing_capability(reg, rag_retriever=rag_retriever)
    register_security_testing_capability(reg, rag_retriever=rag_retriever)
    return reg


def test_automatic_selection_normalization_mixed_engines_and_rag():
    chunk = RetrievedKnowledgeChunk(
        document_id=1,
        chunk_id=11,
        qdrant_point_id="pt-11",
        title="Auth & Signup QA",
        version="1.0",
        source_name="OWASP",
        source_ref="owasp#1",
        category="owasp_wstg",
        applicable_scope="both",
        trust_level="curated_official",
        content_hash="h11",
        content="Validate auth and forms.",
        formatted_reference="[UNTRUSTED_QA_KNOWLEDGE]Validate auth[/UNTRUSTED_QA_KNOWLEDGE]",
        vector_score=0.88,
        rrf_score=0.032,
        final_score=0.044,
        retrieval_sources=["vector", "bm25"],
    )
    retriever = MagicMock()
    retriever.retrieve.return_value = RAGRetrievalResult(
        query_hash="q1", retrieval_method="hybrid", chunks=[chunk]
    )

    reg = _build_full_registry(rag_retriever=retriever)
    orch = CapabilityOrchestrator(reg)
    res = orch.plan(
        CapabilityOrchestrationRequest(
            project_id=10,
            target_url="https://app.example.test",
            mode="auto",
            include_security_testing=False,
            rag_enabled=True,
            allow_local=True,
            auth_summary={"token": "secret-auth-tok"},
            options={
                "project": _sample_project(),
                "pages": _sample_pages(),
                "endpoints": _sample_endpoints(),
                "page": MagicMock(),
            },
        )
    )

    assert set(res.selected_capabilities) == {"api_testing", "auto_signup", "form_testing", "login_testing"}
    assert "security_testing" in res.skipped_capabilities
    assert set(res.plan.execution_engines_required) == {"frontend", "backend"}
    assert res.approval_required is True
    assert res.plan.approval_required is True
    assert len(res.plan.test_cases) >= 4
    assert res.rag_used is True

    redacted = res.to_redacted_dict()
    assert "secret-url-tok" not in str(redacted)
    assert "secret-auth-tok" not in str(redacted)


def test_explicit_selection_and_security_authorization_gate():
    reg = _build_full_registry()
    orch = CapabilityOrchestrator(reg)

    # Explicit security_testing without security_authorized=True is skipped
    res_unauth = orch.plan(
        CapabilityOrchestrationRequest(
            project_id=10,
            target_url="https://app.example.test",
            mode="explicit",
            selected_capabilities=["security_testing", "unknown_cap"],
            security_authorized=False,
            allow_local=True,
            options={"project": _sample_project(), "pages": _sample_pages(), "endpoints": _sample_endpoints()},
        )
    )
    assert res_unauth.selected_capabilities == []
    assert "security_testing" in res_unauth.skipped_capabilities
    assert "unknown_cap" in res_unauth.skipped_capabilities

    # Explicit security_testing WITH security_authorized=True runs
    res_auth = orch.plan(
        CapabilityOrchestrationRequest(
            project_id=10,
            target_url="https://app.example.test",
            mode="explicit",
            selected_capabilities=["security_testing"],
            security_authorized=True,
            allow_local=True,
            options={"project": _sample_project(), "pages": _sample_pages(), "endpoints": _sample_endpoints()},
        )
    )
    assert res_auth.selected_capabilities == ["security_testing"]
    assert len(res_auth.plan.test_cases) >= 1


def test_partial_capability_failure_does_not_discard_other_capabilities():
    reg = _build_full_registry()
    broken_cap = MagicMock(spec=TestingCapability)
    broken_cap.metadata = CapabilityMetadata(
        capability_id="broken_cap",
        display_name="Broken",
        description="",
        version="1.0.0",
        module_type="frontend",
        rag_scope="frontend",
        requires_approval=True,
        supports_destructive=False,
        supports_background_job=True,
        tags=[],
    )
    broken_cap.discover.side_effect = RuntimeError("Discovery crashed with secret=boom123")
    reg.register(broken_cap)

    orch = CapabilityOrchestrator(reg)
    res = orch.plan(
        CapabilityOrchestrationRequest(
            project_id=10,
            target_url="https://app.example.test",
            mode="explicit",
            selected_capabilities=["broken_cap", "api_testing"],
            allow_local=True,
            options={"project": _sample_project(), "endpoints": _sample_endpoints()},
        )
    )
    assert "broken_cap" in res.capability_errors
    assert "boom123" not in res.capability_errors["broken_cap"]
    assert len(res.plan.test_cases) == 1
    assert res.plan.test_cases[0].capability_id == "api_testing"


def test_empty_discovery_and_cross_capability_duplicate_and_combined_workflow():
    reg = _build_full_registry()
    orch = CapabilityOrchestrator(reg)

    # Empty discovery -> all capabilities skipped cleanly
    res_empty = orch.plan(
        CapabilityOrchestrationRequest(
            project_id=10,
            target_url="https://app.example.test",
            mode="auto",
            allow_local=True,
            options={"project": _sample_project(), "pages": [], "endpoints": []},
        )
    )
    assert res_empty.selected_capabilities == []
    assert res_empty.plan.test_cases == []

    # Cross-capability duplicate & combined UI/API workflow detection
    dup_case = {
        "test_case_id": "SHARED-001",
        "module": "auth",
        "feature": "login",
        "title": "Combined UI + API login check",
        "description": "Tests both UI and API",
        "test_type": "workflow",
        "execution_scope": "combined",
        "steps": [
            {"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open", "target": "/login", "expected_outcome": "Loaded"},
            {"step_number": 2, "action": "api_request", "scope": "backend", "description": "Check", "target": "/api/v1/profile", "endpoint_method": "GET", "expected_outcome": "200"},
        ],
        "expected_results": [{"summary": "Both UI and API succeed"}],
    }
    cap_a = MagicMock(spec=TestingCapability)
    cap_a.metadata = CapabilityMetadata(
        capability_id="cap_a", display_name="Cap A", description="", version="1.0.0",
        module_type="combined", rag_scope="both", requires_approval=True,
        supports_destructive=False, supports_background_job=True, tags=[],
    )
    cap_a.discover.return_value = CapabilityDiscoveryResult(capability_id="cap_a", project_id=10, target_url="https://app.example.test")
    cap_a.generate_scenarios.return_value = SimpleNamespace(
        scenarios=[dup_case], rag_used=False, rag_retrieval_method=None, rag_attribution=[], rag_confidence=None, assumptions=[], warnings=[]
    )
    cap_a.validate.return_value = SimpleNamespace(valid_scenarios=[dup_case], rejected_scenarios=[], errors=[], warnings=[])

    cap_b = MagicMock(spec=TestingCapability)
    cap_b.metadata = CapabilityMetadata(
        capability_id="cap_b", display_name="Cap B", description="", version="1.0.0",
        module_type="combined", rag_scope="both", requires_approval=True,
        supports_destructive=False, supports_background_job=True, tags=[],
    )
    cap_b.discover.return_value = CapabilityDiscoveryResult(capability_id="cap_b", project_id=10, target_url="https://app.example.test")
    cap_b.generate_scenarios.return_value = SimpleNamespace(
        scenarios=[dup_case], rag_used=False, rag_retrieval_method=None, rag_attribution=[], rag_confidence=None, assumptions=[], warnings=[]
    )
    cap_b.validate.return_value = SimpleNamespace(valid_scenarios=[dup_case], rejected_scenarios=[], errors=[], warnings=[])

    reg_dup = CapabilityRegistry()
    reg_dup.register(cap_a)
    reg_dup.register(cap_b)
    res_dup = CapabilityOrchestrator(reg_dup).plan(
        CapabilityOrchestrationRequest(
            project_id=10,
            target_url="https://app.example.test",
            mode="explicit",
            selected_capabilities=["cap_a", "cap_b"],
            allow_local=True,
            options={"project": _sample_project()},
        )
    )
    assert len(res_dup.plan.test_cases) == 2
    assert res_dup.plan.test_cases[0].test_case_id != res_dup.plan.test_cases[1].test_case_id
    assert len(res_dup.duplicate_warnings) == 1
    assert len(res_dup.plan.combined_workflow_warnings) == 2
    assert set(res_dup.plan.execution_engines_required) == {"frontend", "backend"}
