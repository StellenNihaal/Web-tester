"""WebTester AI modular Testing Library package.

Exports core contracts and the dependency-injectable CapabilityRegistry
without performing import-time capability registration.
"""

from app.testing_library.contracts import (
    CapabilityBugClassification,
    CapabilityDiscoveryInput,
    CapabilityDiscoveryResult,
    CapabilityExecutionInput,
    CapabilityExecutionResult,
    CapabilityExecutionState,
    CapabilityFunctionalOutcome,
    CapabilityGenerationInput,
    CapabilityGenerationResult,
    CapabilityMetadata,
    CapabilityModuleType,
    CapabilityRAGScope,
    CapabilityValidationResult,
    TestingCapability,
)
from app.testing_library.execution_dispatcher import (
    CapabilityDispatchedJob,
    CapabilityExecutionDispatcher,
    CapabilityExecutionDispatchRequest,
    CapabilityExecutionDispatchResult,
)
from app.testing_library.functional_scenario_generator import (
    FunctionalDiscoveryContext,
    FunctionalScenarioGenerationResult,
    FunctionalScenarioGenerator,
)
from app.testing_library.orchestrator import (
    CapabilityOrchestrationRequest,
    CapabilityOrchestrationResult,
    CapabilityOrchestrator,
    CapabilityPlanItem,
    UnifiedTestPlan,
)
from app.testing_library.persistence_bridge import (
    FunctionalPersistenceResult,
    FunctionalTestCasePersistenceBridge,
)
from app.testing_library.registry import (
    CapabilityNotFoundError,
    CapabilityRegistry,
    DuplicateCapabilityError,
)
from app.testing_library.scenario_model import (
    FUNCTIONAL_SCENARIO_SCHEMA_VERSION,
    ExpectedResult,
    FunctionalTestCase,
    FunctionalTestExecutionRecord,
    FunctionalTestSuite,
    SecretReference,
    TestData,
    TestDependency,
    TestPrecondition,
    TestStep,
    functional_case_from_backend,
    functional_case_from_frontend,
    functional_case_from_test_case_record,
)

__all__ = [
    "CapabilityBugClassification",
    "CapabilityDiscoveryInput",
    "CapabilityDiscoveryResult",
    "CapabilityDispatchedJob",
    "CapabilityExecutionDispatchRequest",
    "CapabilityExecutionDispatchResult",
    "CapabilityExecutionDispatcher",
    "CapabilityExecutionInput",
    "CapabilityExecutionResult",
    "CapabilityExecutionState",
    "CapabilityFunctionalOutcome",
    "CapabilityGenerationInput",
    "CapabilityGenerationResult",
    "CapabilityMetadata",
    "CapabilityModuleType",
    "CapabilityNotFoundError",
    "CapabilityOrchestrationRequest",
    "CapabilityOrchestrationResult",
    "CapabilityOrchestrator",
    "CapabilityPlanItem",
    "CapabilityRAGScope",
    "CapabilityRegistry",
    "CapabilityValidationResult",
    "DuplicateCapabilityError",
    "ExpectedResult",
    "FUNCTIONAL_SCENARIO_SCHEMA_VERSION",
    "FunctionalDiscoveryContext",
    "FunctionalPersistenceResult",
    "FunctionalScenarioGenerationResult",
    "FunctionalScenarioGenerator",
    "FunctionalTestCase",
    "FunctionalTestCasePersistenceBridge",
    "FunctionalTestExecutionRecord",
    "FunctionalTestSuite",
    "SecretReference",
    "TestData",
    "TestDependency",
    "TestPrecondition",
    "TestStep",
    "TestingCapability",
    "UnifiedTestPlan",
    "functional_case_from_backend",
    "functional_case_from_frontend",
    "functional_case_from_test_case_record",
]
