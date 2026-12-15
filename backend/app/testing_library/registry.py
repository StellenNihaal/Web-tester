from typing import Optional

from app.testing_library.contracts import (
    CapabilityMetadata,
    CapabilityModuleType,
    CapabilityRAGScope,
    TestingCapability,
)


class DuplicateCapabilityError(ValueError):
    """Raised when registering a capability whose capability_id is already registered."""


class CapabilityNotFoundError(KeyError):
    """Raised when resolving an unknown or unregistered capability_id."""


class CapabilityRegistry:
    """Explicit, dependency-injectable registry of Testing Library capabilities."""

    def __init__(self) -> None:
        self._capabilities: dict[str, TestingCapability] = {}

    def register(
        self,
        capability: TestingCapability,
        *,
        allow_override: bool = False,
    ) -> CapabilityMetadata:
        """Explicitly register a TestingCapability instance after validating contract and uniqueness."""
        if not isinstance(capability, TestingCapability):
            raise TypeError(
                f"Object {type(capability).__name__!r} does not implement the TestingCapability protocol."
            )
        meta = CapabilityMetadata.model_validate(capability.metadata)
        cid = meta.capability_id
        if cid in self._capabilities and not allow_override:
            raise DuplicateCapabilityError(
                f"Capability '{cid}' is already registered."
            )
        self._capabilities[cid] = capability
        return meta

    def get(self, capability_id: str) -> TestingCapability:
        """Retrieve a registered capability by ID or raise CapabilityNotFoundError."""
        cid = (capability_id or "").strip()
        if not cid or cid not in self._capabilities:
            raise CapabilityNotFoundError(
                f"Capability '{cid or capability_id}' is not registered."
            )
        return self._capabilities[cid]

    def is_registered(self, capability_id: str) -> bool:
        """Return True if capability_id is currently registered."""
        return (capability_id or "").strip() in self._capabilities

    def list_all(
        self,
        *,
        module_type: Optional[CapabilityModuleType] = None,
    ) -> list[CapabilityMetadata]:
        """Return metadata for all registered capabilities, optionally filtered by module_type."""
        items: list[CapabilityMetadata] = []
        for cap in self._capabilities.values():
            meta = cap.metadata
            if module_type is not None and meta.module_type != module_type:
                continue
            items.append(meta)
        return sorted(items, key=lambda m: m.capability_id)

    def resolve_for_scope(self, scope: CapabilityRAGScope) -> list[CapabilityMetadata]:
        """Return capabilities compatible with the requested RAG/testing scope."""
        normalized = (scope or "").strip().lower()
        valid_scopes = {"frontend", "backend", "auto_signup", "both"}
        if normalized not in valid_scopes:
            raise ValueError(
                f"Unsupported scope '{scope}'. Expected one of: {sorted(valid_scopes)}."
            )

        matched: list[CapabilityMetadata] = []
        for cap in self._capabilities.values():
            meta = cap.metadata
            if normalized == "both" or meta.rag_scope in (normalized, "both"):
                matched.append(meta)
        return sorted(matched, key=lambda m: m.capability_id)
