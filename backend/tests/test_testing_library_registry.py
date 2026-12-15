from typing import Any

import pytest
from pydantic import ValidationError

from app.testing_library import (
    CapabilityDiscoveryInput,
    CapabilityDiscoveryResult,
    CapabilityExecutionInput,
    CapabilityExecutionResult,
    CapabilityGenerationInput,
    CapabilityGenerationResult,
    CapabilityMetadata,
    CapabilityNotFoundError,
    CapabilityRegistry,
    CapabilityValidationResult,
    DuplicateCapabilityError,
    TestingCapability,
)


class _DummyCapability:
    def __init__(self, meta: CapabilityMetadata) -> None:
        self._metadata = meta

    @property
    def metadata(self) -> CapabilityMetadata:
        return self._metadata

    def discover(self, ctx: CapabilityDiscoveryInput) -> CapabilityDiscoveryResult:
        return CapabilityDiscoveryResult(
            capability_id=self._metadata.capability_id,
            project_id=ctx.project_id,
            target_url=ctx.target_url,
        )

    def generate_scenarios(self, ctx: CapabilityGenerationInput) -> CapabilityGenerationResult:
        return CapabilityGenerationResult(
            capability_id=self._metadata.capability_id,
            project_id=ctx.project_id,
        )

    def validate(
        self,
        scenarios: list[dict[str, Any]],
        discovery_result: CapabilityDiscoveryResult,
    ) -> CapabilityValidationResult:
        return CapabilityValidationResult(
            capability_id=self._metadata.capability_id,
            is_valid=True,
            valid_scenarios=scenarios,
        )

    def execute(self, ctx: CapabilityExecutionInput) -> CapabilityExecutionResult:
        return CapabilityExecutionResult(
            capability_id=self._metadata.capability_id,
            scenario_id=str(ctx.scenario.get("scenario_id", "SC-01")),
            execution_state="COMPLETED",
            functional_outcome="PASSED",
        )

    def summarize_for_report(self, results: list[CapabilityExecutionResult]) -> dict[str, Any]:
        return {"total": len(results)}


def _meta(
    cid: str = "login_testing",
    module_type: str = "frontend",
    rag_scope: str = "frontend",
) -> CapabilityMetadata:
    return CapabilityMetadata(
        capability_id=cid,
        display_name=f"Capability {cid}",
        module_type=module_type,  # type: ignore[arg-type]
        rag_scope=rag_scope,  # type: ignore[arg-type]
    )


def test_capability_metadata_validation():
    meta = _meta("auto_signup", module_type="frontend", rag_scope="auto_signup")
    assert meta.capability_id == "auto_signup"
    assert meta.requires_approval is True
    assert meta.supports_destructive is False

    for bad_id in ("", "AutoSignup", "1invalid", "bad-id", "bad id"):
        with pytest.raises(ValidationError):
            _meta(bad_id)


def test_contracts_redact_sensitive_fields_and_urls():
    disc_in = CapabilityDiscoveryInput(
        project_id=1,
        target_url="https://app.example.test/login",
        auth_summary={"auth_type": "form", "password": "secret-pw", "token": "tok-123"},
    )
    assert disc_in.auth_summary["password"] == "[REDACTED]"
    assert disc_in.auth_summary["token"] == "[REDACTED]"

    exec_in = CapabilityExecutionInput(
        project_id=1,
        target_url="https://app.example.test/login",
        scenario={"scenario_id": "SC-1"},
        approval_reference={"approved_by": 7, "api_key": "secret-key"},
    )
    assert exec_in.approval_reference["api_key"] == "[REDACTED]"

    gen_res = CapabilityGenerationResult(
        capability_id="login_testing",
        project_id=1,
        scenarios=[{"scenario_id": "SC-1", "password": "raw-password-value"}],
        rag_used=True,
        rag_confidence=0.82,
    )
    gen_summary = gen_res.to_redacted_summary()
    assert "raw-password-value" not in str(gen_summary)

    exec_res = CapabilityExecutionResult(
        capability_id="login_testing",
        scenario_id="SC-1",
        execution_state="COMPLETED",
        functional_outcome="FAILED",
        bug_classification="CONFIRMED_BUG",
        final_url="https://app.example.test/cb?token=secret-tok&ok=1",
        error_message='{"password":"secret-pw"}',
    )
    exec_summary = exec_res.to_redacted_summary()
    assert "secret-tok" not in (exec_summary["final_url"] or "")
    assert "secret-pw" not in (exec_summary["error_message"] or "")


def test_registry_explicit_register_get_and_isolation():
    reg_a = CapabilityRegistry()
    reg_b = CapabilityRegistry()
    assert reg_a.list_all() == []

    cap = _DummyCapability(_meta("login_testing"))
    assert isinstance(cap, TestingCapability)
    reg_a.register(cap)

    assert reg_a.is_registered("login_testing") is True
    assert reg_b.is_registered("login_testing") is False
    assert reg_a.get("login_testing") is cap

    with pytest.raises(CapabilityNotFoundError):
        reg_b.get("login_testing")


def test_registry_rejects_duplicate_unknown_and_invalid_objects():
    reg = CapabilityRegistry()
    cap = _DummyCapability(_meta("form_testing"))
    reg.register(cap)

    with pytest.raises(DuplicateCapabilityError, match="already registered"):
        reg.register(_DummyCapability(_meta("form_testing")))

    # Explicit override allowed only when requested
    cap_v2 = _DummyCapability(_meta("form_testing"))
    reg.register(cap_v2, allow_override=True)
    assert reg.get("form_testing") is cap_v2

    with pytest.raises(CapabilityNotFoundError):
        reg.get("nonexistent_cap")
    with pytest.raises(CapabilityNotFoundError):
        reg.get("   ")

    with pytest.raises(TypeError, match="TestingCapability"):
        reg.register(object())  # type: ignore[arg-type]


def test_registry_filtering_by_module_type_and_scope():
    reg = CapabilityRegistry()
    reg.register(_DummyCapability(_meta("auto_signup", module_type="frontend", rag_scope="auto_signup")))
    reg.register(_DummyCapability(_meta("login_testing", module_type="frontend", rag_scope="frontend")))
    reg.register(_DummyCapability(_meta("api_testing", module_type="backend", rag_scope="backend")))
    reg.register(_DummyCapability(_meta("security_testing", module_type="combined", rag_scope="both")))

    assert [m.capability_id for m in reg.list_all()] == [
        "api_testing",
        "auto_signup",
        "login_testing",
        "security_testing",
    ]
    assert [m.capability_id for m in reg.list_all(module_type="frontend")] == [
        "auto_signup",
        "login_testing",
    ]
    assert [m.capability_id for m in reg.list_all(module_type="backend")] == ["api_testing"]

    assert [m.capability_id for m in reg.resolve_for_scope("frontend")] == [
        "login_testing",
        "security_testing",
    ]
    assert [m.capability_id for m in reg.resolve_for_scope("backend")] == [
        "api_testing",
        "security_testing",
    ]
    assert [m.capability_id for m in reg.resolve_for_scope("auto_signup")] == [
        "auto_signup",
        "security_testing",
    ]
    assert len(reg.resolve_for_scope("both")) == 4

    with pytest.raises(ValueError, match="Unsupported scope"):
        reg.resolve_for_scope("invalid")  # type: ignore[arg-type]
