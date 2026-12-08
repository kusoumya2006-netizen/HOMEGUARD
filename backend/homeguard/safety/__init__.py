"""Phase 5/8 Help interrupt and multi-signal Emergency fast-path package."""

from homeguard.persistence.errors import AuditStorageRequiredError
from homeguard.safety.coordinator import SafetyCoordinator
from homeguard.safety.models import (
    DEGRADED_HELP_RESPONSE,
    EMERGENCY_RESPONSE_DEFAULT,
    HELP_RESPONSE_DEFAULT,
    SUPPORTED_EMERGENCY_PREEMPTION_STATES,
    UNSUPPORTED_MVP_STATES,
    EmergencyStateSnapshot,
    HelpRequestResult,
    InMemoryStaticPromptPlayer,
    SafetyAuthorizationError,
    SafetyError,
    SafetyStateView,
    SafetyTransitionError,
    StaticPromptPlayerPort,
    StaticPromptResponse,
)
from homeguard.safety.signals import (
    CalmCheckResolution,
    EmergencyLatencyMeasurement,
    EmergencySignalDecision,
    EmergencySignalInput,
    MultiSignalEmergencyEvaluator,
    measure_latency,
)

__all__ = [
    "AuditStorageRequiredError",
    "CalmCheckResolution",
    "DEGRADED_HELP_RESPONSE",
    "EMERGENCY_RESPONSE_DEFAULT",
    "EmergencyLatencyMeasurement",
    "EmergencySignalDecision",
    "EmergencySignalInput",
    "EmergencyStateSnapshot",
    "HELP_RESPONSE_DEFAULT",
    "HelpRequestResult",
    "InMemoryStaticPromptPlayer",
    "MultiSignalEmergencyEvaluator",
    "SUPPORTED_EMERGENCY_PREEMPTION_STATES",
    "SafetyAuthorizationError",
    "SafetyCoordinator",
    "SafetyError",
    "SafetyStateView",
    "SafetyTransitionError",
    "StaticPromptPlayerPort",
    "StaticPromptResponse",
    "UNSUPPORTED_MVP_STATES",
    "measure_latency",
]
