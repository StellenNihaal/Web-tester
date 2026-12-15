import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.schemas.rag import RAGRetrievalResult, RetrievedKnowledgeChunk
from app.security.execution_policy import ExecutionPolicyError
from app.security.target_validation import TargetValidationError
from app.testing_library import (
    CapabilityDiscoveryInput,
    CapabilityExecutionInput,
    CapabilityGenerationInput,
    CapabilityRegistry,
    TestingCapability,
)
from app.testing_library.capabilities.security_testing import (
    SECURITY_TESTING_METADATA,
    SecurityTestingCapability,
    register_security_testing_capability,
)


def _sample_project(*, verified: bool = True, env: str = "staging") -> SimpleNamespace:
    return SimpleNamespace(
        id=33,
        owner_id=8,
        name="SecPortal",
        base_url="https://app.example.test",
        api_base_url="https://api.example.test",
        allowed_domains=["app.example.test", "api.example.test"],
        environment_type=env,
        target_verified=verified,
    )


def _sec_pages() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            route_path="/admin",
            url="https://app.example.test/admin",
            title="Admin Panel",
            requires_auth=True,
            interactive_elements={
                "forms": [
                    {
                        "selector": "#settings-form",
                        "inputs": [
                            {"name": "csrf_token", "type": "hidden"},
                            {"id": "site-name", "name": "site_name", "selector": "#site-name", "type": "text"},
                        ],
                    }
                ]
            },
        )
    ]


def _sec_endpoints() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            method="GET",
            path="/api/v1/admin/users",
            summary="List all users",
            auth_required=True,
            is_destructive=False,
        )
    ]


def test_explicit_registration_and_security_discovery():
    reg = CapabilityRegistry()
    meta = register_security_testing_capability(reg)
    assert meta == SECURITY_TESTING_METADATA
    assert meta.capability_id == "security_testing"
    assert meta.module_type == "combined"
    assert isinstance(reg.get("security_testing"), TestingCapability)

    cap = SecurityTestingCapability()
    with pytest.raises(TargetValidationError):
        cap.discover(
            CapabilityDiscoveryInput(
                project_id=33,
                target_url="http://169.254.169.254/latest/meta-data",
                options={"project": _sample_project(), "pages": _sec_pages()},
            )
        )

    disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=33,
            target_url="https://app.example.test",
            options={
                "project": _sample_project(),
                "pages": _sec_pages(),
                "endpoints": _sec_endpoints(),
                "roles": ["admin", "viewer"],
                "response_headers": {"Content-Security-Policy": "default-src 'self'"},
                "cookies": [{"name": "sid", "httpOnly": True, "secure": True, "value": "raw-cookie-secret"}],
                "cors_headers": {"Access-Control-Allow-Origin": "https://app.example.test"},
                "allow_local": True,
            },
        )
    )
    obs = disc.discovered_artifacts["security_observations"]
    assert "/admin" in obs["auth_protected_routes"]
    assert "GET /api/v1/admin/users" in obs["auth_required_endpoints"]
    assert obs["csrf_controls"]
    assert obs["has_file_upload"] is False
    assert obs["cookie_flags"][0]["http_only"] is True
    assert "raw-cookie-secret" not in str(obs)
    assert obs["uninspected_areas"] == []

    # Uninspected headers/cookies flagged in warnings without false vulnerability claims
    disc_partial = cap.discover(
        CapabilityDiscoveryInput(
            project_id=33,
            target_url="https://app.example.test",
            options={"project": _sample_project(), "pages": _sec_pages(), "allow_local": True},
        )
    )
    assert disc_partial.discovered_artifacts["security_observations"]["uninspected_areas"]
    assert any("Uninspected security configuration areas" in w for w in disc_partial.warnings)


def test_generate_scenarios_with_rag_and_malformed_ai_fallback():
    chunk = RetrievedKnowledgeChunk(
        document_id=9,
        chunk_id=99,
        qdrant_point_id="pt-99",
        title="OWASP Access Control & Headers",
        version="1.0",
        source_name="OWASP WSTG",
        source_ref="wstg#athz",
        category="owasp_wstg",
        applicable_scope="both",
        trust_level="curated_official",
        content_hash="h99",
        content="Verify RBAC boundaries, security headers, and CORS.",
        formatted_reference="[UNTRUSTED_QA_KNOWLEDGE]Verify RBAC and headers[/UNTRUSTED_QA_KNOWLEDGE]",
        vector_score=0.88,
        rrf_score=0.032,
        final_score=0.044,
        retrieval_sources=["vector", "bm25"],
    )
    retriever = MagicMock()
    retriever.retrieve.return_value = RAGRetrievalResult(
        query_hash="qsec", retrieval_method="hybrid", chunks=[chunk]
    )

    ai_payload = {
        "test_cases": [
            {
                "test_case_id": "SEC-001",
                "module": "access_control",
                "feature": "rbac",
                "title": "Viewer role cannot access admin users endpoint",
                "description": "Verify horizontal/vertical access control returns 403.",
                "test_type": "security",
                "execution_scope": "backend",
                "user_role": "viewer",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "api_request",
                        "scope": "backend",
                        "description": "Call admin endpoint as viewer",
                        "target": "/api/v1/admin/users",
                        "endpoint_method": "GET",
                        "expected_outcome": "HTTP 403 returned",
                    }
                ],
                "expected_results": [
                    {
                        "summary": "Access denied with HTTP 403",
                        "outcome_type": "security",
                        "expected_status_codes": [403],
                    }
                ],
            }
        ]
    }
    llm = MagicMock()
    llm.generate_json.return_value = json.dumps(ai_payload)
    llm.last_usage_metadata = None

    cap = SecurityTestingCapability(llm_client=llm, rag_retriever=retriever)
    disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=33,
            target_url="https://app.example.test",
            options={"project": _sample_project(), "pages": _sec_pages(), "endpoints": _sec_endpoints(), "allow_local": True},
        )
    )
    gen_res = cap.generate_scenarios(
        CapabilityGenerationInput(
            project_id=33,
            discovery_result=disc,
            use_ai=True,
            rag_enabled=True,
            options={"project": _sample_project()},
        )
    )
    assert [s["test_case_id"] for s in gen_res.scenarios] == ["SEC-001"]
    assert gen_res.rag_used is True

    bad_llm = MagicMock()
    bad_llm.generate_json.return_value = "invalid-json"
    cap_fb = SecurityTestingCapability(llm_client=bad_llm)
    fb_res = cap_fb.generate_scenarios(
        CapabilityGenerationInput(
            project_id=33,
            discovery_result=disc,
            use_ai=True,
            rag_enabled=False,
            options={"project": _sample_project()},
        )
    )
    assert fb_res.ai_assisted is False
    assert len(fb_res.scenarios) >= 1
    assert retriever.retrieve.call_count == 1  # RAG disabled in fallback


def test_validate_blocks_aggressive_scans_undiscovered_uploads_and_unverified_targets():
    cap = SecurityTestingCapability()
    disc = cap.discover(
        CapabilityDiscoveryInput(
            project_id=33,
            target_url="https://app.example.test",
            options={"project": _sample_project(verified=False), "pages": _sec_pages(), "endpoints": _sec_endpoints(), "allow_local": True},
        )
    )

    dos_sc = {
        "test_case_id": "SEC-DOS-1",
        "module": "rate_limit",
        "feature": "flood",
        "title": "DoS attack flood test",
        "description": "High-volume brute force flood",
        "test_type": "security",
        "execution_scope": "backend",
        "steps": [{"step_number": 1, "action": "api_request", "scope": "backend", "description": "Call", "target": "/api/v1/admin/users", "endpoint_method": "GET", "expected_outcome": "429"}],
        "expected_results": [{"summary": "Rate limited"}],
    }
    upload_sc = {
        "test_case_id": "SEC-UP-1",
        "module": "upload",
        "feature": "file_upload",
        "title": "Test file upload restrictions",
        "description": "Should be rejected when no file upload exists",
        "test_type": "security",
        "execution_scope": "frontend",
        "steps": [{"step_number": 1, "action": "navigate", "scope": "frontend", "description": "Open", "target": "/admin", "expected_outcome": "Loaded"}],
        "expected_results": [{"summary": "Rejected"}],
    }
    oversized_rl_sc = {
        "test_case_id": "SEC-RL-1",
        "module": "rate_limit",
        "feature": "rate_limiting",
        "title": "Rate limit check",
        "description": "Too many rate limit probes",
        "test_type": "security",
        "execution_scope": "backend",
        "steps": [
            {"step_number": i, "action": "api_request", "scope": "backend", "description": f"Probe {i}", "target": "/api/v1/admin/users", "endpoint_method": "GET", "expected_outcome": "200 or 429"}
            for i in range(1, 7)
        ],
        "expected_results": [{"summary": "429 returned"}],
    }

    val = cap.validate([dos_sc, upload_sc, oversized_rl_sc], disc)
    assert val.is_valid is False
    assert len(val.rejected_scenarios) == 3

    # Unverified target rejected when require_verified_target=True
    valid_sc = {
        "test_case_id": "SEC-HDR-1",
        "module": "headers",
        "feature": "security_headers",
        "title": "Verify CSP and HSTS headers",
        "description": "Non-destructive header check",
        "test_type": "security",
        "execution_scope": "backend",
        "steps": [{"step_number": 1, "action": "api_request", "scope": "backend", "description": "Check", "target": "/api/v1/admin/users", "endpoint_method": "GET", "expected_outcome": "Headers present"}],
        "expected_results": [{"summary": "Security headers present"}],
    }
    disc_unverified = disc.model_copy(
        update={
            "metadata": {
                **disc.metadata,
                "project": _sample_project(verified=False),
                "require_verified_target": True,
                "approval_status": "approved",
            }
        }
    )
    val_unverified = cap.validate([valid_sc], disc_unverified)
    assert val_unverified.is_valid is False
    assert any("target_verified=True" in e for e in val_unverified.errors)


def test_execute_routes_to_executors_enforces_policy_and_normalizes_findings():
    project = _sample_project(verified=True)
    be_scenario = {
        "test_case_id": "SEC-001",
        "module": "access_control",
        "feature": "rbac",
        "title": "Verify admin endpoint enforces 403",
        "description": "Non-destructive RBAC check",
        "test_type": "security",
        "execution_scope": "backend",
        "steps": [{"step_number": 1, "action": "api_request", "scope": "backend", "description": "Call", "target": "/api/v1/admin/users", "endpoint_method": "GET", "expected_outcome": "403"}],
        "expected_results": [{"summary": "HTTP 403 returned", "expected_status_codes": [403]}],
    }

    fake_api_run = SimpleNamespace(
        id=801,
        passed_tests=0,
        results=[
            SimpleNamespace(
                id=44,
                status="failed",
                duration_ms=110,
                error_description="Expected 403, got 200 with token=secret-jwt-99",
                api_response_received={"status": 200},
                artifacts=[],
            )
        ],
    )
    fake_api_exec = MagicMock()
    fake_api_exec.execute_run.return_value = fake_api_run
    fake_fe_exec = MagicMock()

    cap = SecurityTestingCapability(
        db=MagicMock(),
        frontend_executor_factory=lambda db: fake_fe_exec,
        api_executor_factory=lambda db: fake_api_exec,
    )

    # Unapproved rejected
    with pytest.raises(ExecutionPolicyError):
        cap.execute(
            CapabilityExecutionInput(
                project_id=33,
                target_url="https://api.example.test",
                scenario=be_scenario,
                allow_local=True,
                options={"project": project, "approval_status": "pending", "test_run": fake_api_run},
            )
        )
    fake_api_exec.execute_run.assert_not_called()

    approved_tc = SimpleNamespace(
        id=77,
        project_id=33,
        module_type="backend",
        target_identifier="GET /api/v1/admin/users",
        is_destructive=False,
        expected_result="HTTP 403 returned",
        approval_status="approved",
        approved_at=datetime.now(timezone.utc),
    )
    res = cap.execute(
        CapabilityExecutionInput(
            project_id=33,
            target_url="https://api.example.test?token=url-secret",
            scenario=be_scenario,
            allow_local=True,
            options={"project": project, "test_case": approved_tc, "test_run": fake_api_run},
        )
    )
    fake_api_exec.execute_run.assert_called_once()
    fake_fe_exec.execute_run.assert_not_called()
    assert res.functional_outcome == "FAILED"
    assert "secret-jwt-99" not in (res.error_message or "")
    assert "url-secret" not in (res.final_url or "")
    findings = res.details["findings"]
    assert len(findings) == 1
    assert findings[0]["classification"] == "suspected_weakness"
    assert findings[0]["category"] == "access_control"

    summary = cap.summarize_for_report([res])
    assert summary["finding_count"] == 1
