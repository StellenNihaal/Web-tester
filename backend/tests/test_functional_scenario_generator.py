import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.schemas.rag import RAGRetrievalResult, RetrievedKnowledgeChunk
from app.testing_library import (
    FunctionalDiscoveryContext,
    FunctionalScenarioGenerator,
)


def _sample_context(*, business_rules: list[str] | None = None) -> FunctionalDiscoveryContext:
    return FunctionalDiscoveryContext.from_discovery_records(
        project=SimpleNamespace(
            id=5,
            name="ServiceDesk Portal",
            base_url="https://app.example.test",
            api_base_url="https://api.example.test",
        ),
        pages=[
            SimpleNamespace(
                route_path="/bookings",
                url="https://app.example.test/bookings?token=secret-q",
                title="Bookings",
                requires_auth=True,
                interactive_elements={
                    "forms": [
                        {
                            "selector": "#booking-form",
                            "inputs": [
                                {"id": "visitor-email", "name": "email", "selector": "#visitor-email", "type": "email"}
                            ],
                        }
                    ],
                    "buttons": [{"id": "book-btn", "selector": "#book-btn", "text": "Book"}],
                },
            ),
            SimpleNamespace(
                route_path="/reports",
                url="https://app.example.test/reports",
                title="Reports",
                requires_auth=True,
                interactive_elements={},
            ),
        ],
        endpoints=[
            SimpleNamespace(
                method="POST",
                path="/api/v1/bookings",
                summary="Create booking",
                auth_required=True,
                is_destructive=False,
                request_schema={"type": "object"},
                response_schema={"type": "object"},
            ),
            SimpleNamespace(
                method="GET",
                path="/api/v1/bookings",
                summary="List bookings",
                auth_required=True,
                is_destructive=False,
                request_schema=None,
                response_schema={"type": "array"},
            ),
        ],
        roles=["admin", "receptionist"],
        configurations={"timezone": "UTC", "api_key": "secret-cfg-key"},
        capability_refs=["form_testing", "api_testing"],
        business_rules=business_rules or [],
    )


def _make_rag_chunk() -> RetrievedKnowledgeChunk:
    return RetrievedKnowledgeChunk(
        document_id=7,
        chunk_id=77,
        qdrant_point_id="pt-77",
        title="Workflow & Boundary Testing",
        version="1.0",
        source_name="ISTQB",
        source_ref="istqb#wf",
        category="istqb",
        applicable_scope="both",
        trust_level="curated_official",
        content_hash="h77",
        content="Test positive, negative, and boundary workflows across roles.",
        formatted_reference="[UNTRUSTED_QA_KNOWLEDGE]Test positive and negative workflows[/UNTRUSTED_QA_KNOWLEDGE]",
        vector_score=0.87,
        rrf_score=0.031,
        final_score=0.042,
        retrieval_sources=["vector", "bm25"],
    )


def test_empty_discovery_rejected_and_context_redacts_secrets():
    empty_ctx = FunctionalDiscoveryContext(project_name="EmptyApp")
    gen = FunctionalScenarioGenerator()
    with pytest.raises(ValueError, match="without discovered routes or API endpoints"):
        gen.generate(empty_ctx, use_ai=False)

    ctx = _sample_context()
    assert "secret-q" not in ctx.routes[0]["url"]
    assert ctx.configurations["api_key"] == "[REDACTED]"


def test_rag_disabled_vs_enabled_multimodule_ui_api_role_workflow():
    ctx = _sample_context()  # no explicit business_rules -> flags assumptions
    retriever = MagicMock()
    retriever.retrieve.return_value = RAGRetrievalResult(
        query_hash="qfunc", retrieval_method="hybrid", chunks=[_make_rag_chunk()]
    )

    ai_payload = {
        "test_cases": [
            {
                "test_case_id": "FUNC-001",
                "module": "bookings",
                "feature": "create_booking",
                "title": "Receptionist creates booking in UI and verifies via API",
                "description": "Combined UI + API workflow for receptionist role.",
                "priority": "P0",
                "severity": "critical",
                "test_type": "workflow",
                "execution_scope": "combined",
                "user_role": "receptionist",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "navigate",
                        "scope": "frontend",
                        "description": "Open bookings page",
                        "target": "/bookings",
                        "expected_outcome": "Bookings form loads",
                    },
                    {
                        "step_number": 2,
                        "action": "fill",
                        "scope": "frontend",
                        "description": "Enter visitor email",
                        "target": "#visitor-email",
                        "input_data": {"email": "qa@example.test"},
                        "expected_outcome": "Email populated",
                    },
                    {
                        "step_number": 3,
                        "action": "api_request",
                        "scope": "backend",
                        "description": "Verify booking in API",
                        "target": "/api/v1/bookings",
                        "endpoint_method": "GET",
                        "expected_outcome": "200 OK with booking",
                    },
                ],
                "expected_results": [
                    {"summary": "Booking persisted and visible", "outcome_type": "business_state"}
                ],
                "capability_id": "form_testing",
            },
            {
                "test_case_id": "FUNC-002",
                "module": "bookings",
                "feature": "validation",
                "title": "Booking form rejects invalid email boundary",
                "description": "Negative validation check for booking form.",
                "priority": "P1",
                "severity": "high",
                "test_type": "negative",
                "execution_scope": "frontend",
                "user_role": "admin",
                "dependencies": [
                    {"dependency_type": "test_case", "target_id": "FUNC-001", "required_outcome": "PASSED"},
                    {"dependency_type": "test_case", "target_id": "FUNC-MISSING", "required_outcome": "PASSED"},
                ],
                "steps": [
                    {
                        "step_number": 1,
                        "action": "fill",
                        "scope": "frontend",
                        "description": "Fill invalid email",
                        "target": "#visitor-email",
                        "input_data": {"email": "bad-email"},
                        "expected_outcome": "Validation error shown",
                    }
                ],
                "expected_results": [
                    {"summary": "Validation error displayed", "outcome_type": "validation_error"}
                ],
            },
        ],
        "assumptions": ["Receptionist role has create-booking permission"],
        "manual_confirmations_required": ["Confirm duplicate-booking window policy"],
    }

    llm = MagicMock()
    llm.generate_json.return_value = json.dumps(ai_payload)
    llm.last_usage_metadata = {"prompt_tokens": 420, "candidates_tokens": 310}

    # 1) RAG disabled -> 0 retrieval calls
    gen_no_rag = FunctionalScenarioGenerator(
        llm_client=llm, rag_retriever=retriever, rag_enabled=False
    )
    res_no_rag = gen_no_rag.generate(ctx, use_ai=True)
    assert retriever.retrieve.call_count == 0
    assert res_no_rag.rag_used is False
    assert res_no_rag.ai_assisted is True
    assert res_no_rag.module_counts == {"bookings": 2}
    assert res_no_rag.category_counts == {"workflow": 1, "negative": 1}
    assert "route:/reports" in res_no_rag.uncovered_observations
    assert any("Explicit business rules" in a for a in res_no_rag.assumptions)
    assert any("Removed unresolved dependency 'FUNC-MISSING'" in w for w in res_no_rag.warnings)

    # 2) RAG enabled -> prompt separation + attribution + token_usage
    gen_rag = FunctionalScenarioGenerator(
        llm_client=llm, rag_retriever=retriever, rag_enabled=True
    )
    res_rag = gen_rag.generate(ctx, use_ai=True)
    assert retriever.retrieve.call_count == 1
    prompt_sent = llm.generate_json.call_args.args[1]
    assert "ACTUAL_WEBSITE_OBSERVATIONS" in prompt_sent
    assert "RETRIEVED_QA_KNOWLEDGE" in prompt_sent
    assert res_rag.rag_used is True
    assert res_rag.rag_retrieval_method == "hybrid"
    assert res_rag.rag_attribution[0]["chunk_id"] == 77
    assert res_rag.token_usage == {"prompt_tokens": 420, "candidates_tokens": 310}


def test_grounding_duplicates_and_secret_audit_rejections():
    ctx = _sample_context(business_rules=["Bookings require valid email"])
    bad_payload = {
        "test_cases": [
            {
                "test_case_id": "FUNC-001",
                "module": "bookings",
                "feature": "create",
                "title": "Valid grounded case",
                "description": "Valid scenario",
                "test_type": "positive",
                "execution_scope": "frontend",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "navigate",
                        "scope": "frontend",
                        "description": "Go to bookings",
                        "target": "/bookings",
                        "expected_outcome": "Loaded",
                    }
                ],
                "expected_results": [{"summary": "Loaded cleanly"}],
            },
            # Near-duplicate of FUNC-001
            {
                "test_case_id": "FUNC-002",
                "module": "bookings",
                "feature": "create",
                "title": "Valid grounded case",
                "description": "Near duplicate scenario",
                "test_type": "positive",
                "execution_scope": "frontend",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "navigate",
                        "scope": "frontend",
                        "description": "Go to bookings",
                        "target": "/bookings",
                        "expected_outcome": "Loaded",
                    }
                ],
                "expected_results": [{"summary": "Loaded cleanly"}],
            },
            # Hallucinated route
            {
                "test_case_id": "FUNC-003",
                "module": "admin",
                "feature": "secret",
                "title": "Invented route",
                "description": "Should be rejected",
                "execution_scope": "frontend",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "navigate",
                        "scope": "frontend",
                        "description": "Go to invented route",
                        "target": "/admin-secret",
                        "expected_outcome": "Loaded",
                    }
                ],
                "expected_results": [{"summary": "Loaded"}],
            },
            # Hallucinated selector
            {
                "test_case_id": "FUNC-004",
                "module": "bookings",
                "feature": "form",
                "title": "Invented selector",
                "description": "Should be rejected",
                "execution_scope": "frontend",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "fill",
                        "scope": "frontend",
                        "description": "Fill invented selector",
                        "target": "#nonexistent-input",
                        "expected_outcome": "Filled",
                    }
                ],
                "expected_results": [{"summary": "Filled"}],
            },
            # Inline secret leak in description
            {
                "test_case_id": "FUNC-005",
                "module": "bookings",
                "feature": "auth",
                "title": "Secret leak case",
                "description": "Login using password=LeakedPassword999",
                "execution_scope": "frontend",
                "steps": [
                    {
                        "step_number": 1,
                        "action": "navigate",
                        "scope": "frontend",
                        "description": "Open bookings",
                        "target": "/bookings",
                        "expected_outcome": "Loaded",
                    }
                ],
                "expected_results": [{"summary": "Loaded"}],
            },
        ]
    }
    llm = MagicMock()
    llm.generate_json.return_value = json.dumps(bad_payload)

    gen = FunctionalScenarioGenerator(llm_client=llm, rag_enabled=False)
    res = gen.generate(ctx, use_ai=True)
    kept_ids = [c.test_case_id for c in res.suite.test_cases]
    assert kept_ids == ["FUNC-001", "FUNC-002"]
    assert len(res.rejected_scenarios) == 3
    assert any("Near-duplicate" in w for w in res.duplicate_warnings)


def test_malformed_gemini_response_falls_back_to_deterministic_suite():
    ctx = _sample_context()
    llm = MagicMock()
    llm.generate_json.return_value = "NOT VALID JSON AT ALL {{{"

    gen = FunctionalScenarioGenerator(llm_client=llm, rag_enabled=False)
    res = gen.generate(ctx, use_ai=True, max_cases=4)
    assert res.ai_assisted is False
    assert len(res.suite.test_cases) >= 2
    assert any("deterministic observation-grounded fallback" in w for w in res.warnings)
