"""Deterministic task routine domain models, 5-category verification, and scheduler."""

from homeguard.tasks.models import (
    DEFAULT_DEMO_TASK_TITLES,
    RoutineStatusSnapshot,
    build_demo_task_specs,
)
from homeguard.tasks.runner import DeterministicRoutineRunner
from homeguard.tasks.scheduler import ReminderScheduler, SchedulerTickReport
from homeguard.tasks.verification import (
    PhysicalSensorEvent,
    SensorMapping,
    SensorMappingValidationError,
    StepEvaluationResult,
    evaluate_step_completion,
    validate_sensor_mapping,
)
from homeguard.tasks.voice import (
    VoiceTaskCoordinator,
    VoiceTurnOutcome,
    build_task_question_prompt,
)

__all__ = [
    "DEFAULT_DEMO_TASK_TITLES",
    "DeterministicRoutineRunner",
    "PhysicalSensorEvent",
    "ReminderScheduler",
    "RoutineStatusSnapshot",
    "SchedulerTickReport",
    "SensorMapping",
    "SensorMappingValidationError",
    "StepEvaluationResult",
    "VoiceTaskCoordinator",
    "VoiceTurnOutcome",
    "build_demo_task_specs",
    "build_task_question_prompt",
    "evaluate_step_completion",
    "validate_sensor_mapping",
]
