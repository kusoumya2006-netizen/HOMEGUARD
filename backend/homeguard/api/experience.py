"""Authenticated Experience Centre sandbox, architecture explorer, & AI Guide routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from homeguard.experience import (
    ExperienceDemoError,
    ExperienceDemoManager,
    HomeguardGuideService,
    PublicDemoError,
    PublicDemoManager,
)
from homeguard.security.dependencies import require_authenticated_session, require_csrf
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1", tags=["experience"])


class ExperienceActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=2, max_length=64)
    utterance: str | None = Field(default=None, max_length=256)


class GuideAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    section: str = Field(default="experience", min_length=1, max_length=64)
    skill_level: Literal["beginner", "technical"] = "beginner"
    presentation_mode: bool = False


def _get_demo_manager(request: Request) -> ExperienceDemoManager:
    mgr = getattr(request.app.state, "experience_manager", None)
    if not isinstance(mgr, ExperienceDemoManager):
        mgr = ExperienceDemoManager()
        request.app.state.experience_manager = mgr
    return mgr


def _get_guide_service(request: Request) -> HomeguardGuideService:
    svc = getattr(request.app.state, "guide_service", None)
    if not isinstance(svc, HomeguardGuideService):
        svc = HomeguardGuideService()
        request.app.state.guide_service = svc
    return svc


_ARCHITECTURE_MODULES: list[dict[str, Any]] = [
    {
        "id": "door_adapter",
        "title": "Smart-Door Adapter Boundary",
        "layer": "Hardware & Input",
        "status": "Simulated (Hardware Deferred)",
        "beginner_summary": (
            "Detects when the front door opens in simulator mode without pretending "
            "the door sensor knows who walked inside."
        ),
        "technical_summary": (
            "`DoorAdapterPort` (`adapters/door/ports.py`) decouples vendor devices from "
            "orchestration. `SimulatorAdapter` filters dev/demo events through dedupe, "
            "debounce, cooldown, and heartbeat watchdogs; `DeferredClientDoorAdapter` "
            "holds the clean boundary for future SwitchBot hardware."
        ),
        "why_exists": (
            "Isolates physical sensor protocols and unreliable connections from safety logic."
        ),
        "interactions": "Emits canonical `DoorEvent`s into `ArrivalController.handle_door_event`.",
        "real_example": (
            "`SimulatorAdapter.trigger_door_open()` -> `DOOR_OPENED` -> `DOOR_OPEN_DETECTED`."
        ),
        "safety_boundary": (
            "Disconnected or stale adapters (`OFFLINE` >300s) refuse non-heartbeat events "
            "(`HTTP 503`) and never produce `SENSOR_VERIFIED` or child identity proof."
        ),
        "source_files": [
            "backend/homeguard/adapters/door/ports.py",
            "backend/homeguard/adapters/door/simulator.py",
            "backend/homeguard/adapters/door/deferred_client/adapter.py",
        ],
    },
    {
        "id": "arrival_fsm",
        "title": "Arrival FSM & Identity Gate",
        "layer": "Deterministic Core",
        "status": "Implemented & Verified",
        "beginner_summary": (
            "Tracks whether someone entered via the door, whether the child checked in, and "
            "whether a parent verified them — never confusing a door event with identity."
        ),
        "technical_summary": (
            "15-state deterministic FSM (`ArrivalController`) managing `IDLE`, "
            "`ARRIVAL_CONFIRMATION`, `SESSION_ACTIVE`, task prompting, `HELP_INTERRUPT`, "
            "`PARENT_PAUSED`, `DEGRADED_RECOVERY_MODE`, and `EMERGENCY_ACTIVE` atomically."
        ),
        "why_exists": (
            "Prevents LLMs or unauthenticated signals from owning household safety state."
        ),
        "interactions": (
            "Coordinates `SessionRepository`, `DeterministicRoutineRunner`, "
            "and `SafetyCoordinator`."
        ),
        "real_example": (
            "`DOOR_OPEN_DETECTED` -> `CHILD_SELF_CONFIRMED` (unverified) -> `PARENT_CONFIRMED`."
        ),
        "safety_boundary": (
            "Only authenticated `CONFIRM_ARRIVAL` permission grants `identity_verified = True`."
        ),
        "source_files": [
            "backend/homeguard/orchestrator/arrival_controller.py",
            "backend/homeguard/domain/enums.py",
        ],
    },
    {
        "id": "routine_engine",
        "title": "Deterministic Routine Engine",
        "layer": "Deterministic Core",
        "status": "Implemented & Verified",
        "beginner_summary": (
            "Guides children step-by-step through ordered tasks (3 seeded defaults, "
            "expandable by parents) and labels clearly how each step was finished."
        ),
        "technical_summary": (
            "`DeterministicRoutineRunner` & `ReminderScheduler` enforce sequential step order "
            "and exact 5-category provenance (`SENSOR_VERIFIED`, `PARENT_VERIFIED`, "
            "`CHILD_REPORTED`, `DURATION_ELAPSED`, `UNVERIFIED`)."
        ),
        "why_exists": (
            "Ensures a spoken 'done' or expired timer is never falsely shown as verified proof."
        ),
        "interactions": "Reads `TASK_STEPS`, writes `SESSION_STEP_STATES` & `REMINDER_JOBS`.",
        "real_example": (
            "Parent override calls `/api/v1/sessions/{id}/steps/{step}/override` "
            "-> `PARENT_VERIFIED`."
        ),
        "safety_boundary": (
            "Cannot auto-upgrade lower provenance to `SENSOR_VERIFIED`; steps referenced by "
            "history reject deletion (`HTTP 409`)."
        ),
        "source_files": [
            "backend/homeguard/tasks/runner.py",
            "backend/homeguard/tasks/scheduler.py",
            "backend/homeguard/persistence/session_repository.py",
        ],
    },
    {
        "id": "voice_pipeline",
        "title": "Local Voice Pipeline",
        "layer": "Hardware & Input",
        "status": "Simulated Default + Experimental Native",
        "beginner_summary": (
            "Lets a child answer routine prompts verbally in local memory without ever saving "
            "audio clips or spoken transcripts to disk."
        ),
        "technical_summary": (
            "`VoiceTaskCoordinator` & `SpeechWorkerService` hold `16 kHz PCM16 mono` buffers "
            "in RAM, run `SimulatedSTTProvider` (default) or experimental "
            "`MacOSNativeSTTProvider` (`requiresOnDeviceRecognition=true`), classify intent "
            "deterministically, and zeroize memory."
        ),
        "why_exists": (
            "Delivers gentle voice interaction while protecting child speech privacy offline."
        ),
        "interactions": "Records only `CHILD_REPORTED` step outcomes via `ArrivalController`.",
        "real_example": (
            "'Yes, I finished it' -> `DeterministicIntentClassifier` "
            "-> `CHILD_REPORTED` + zeroized RAM."
        ),
        "safety_boundary": (
            "Voice alone never triggers `SENSOR_VERIFIED` or `PARENT_CONFIRMED`, and "
            "SQLCipher triggers block disk transcript retention under Zero-Transcript Mode."
        ),
        "source_files": [
            "backend/homeguard/tasks/voice.py",
            "backend/homeguard/adapters/speech/buffers.py",
            "backend/homeguard/adapters/speech/macos_native.py",
            "native/macos_speech/",
        ],
    },
    {
        "id": "safety_coordinator",
        "title": "Help & Emergency Safety Coordinator",
        "layer": "Deterministic Core",
        "status": "Implemented & Verified (Simulator Button)",
        "beginner_summary": (
            "Handles Help requests gracefully by pausing reminders, and guarantees emergencies "
            "stay active even if an alarm is silenced until a parent clears them."
        ),
        "technical_summary": (
            "`SafetyCoordinator` manages `HELP_INTERRUPT`, `ESCALATED_HELP`, and fail-safe "
            "`EMERGENCY_ACTIVE` preemption across ASR/LLM/storage availability."
        ),
        "why_exists": (
            "Guarantees safety alerts never silently vanish on restart or alarm ack."
        ),
        "interactions": (
            "Pauses/resumes `ReminderScheduler` and writes mandatory durable `CLEAR_EMERGENCY`."
        ),
        "real_example": (
            "`ack-emergency` sets `alarm_silenced=True`; `clear-emergency` requires "
            "`ADMIN_PARENT` + step-up."
        ),
        "safety_boundary": (
            "Cannot clear `EMERGENCY_ACTIVE` if durable `AUDIT_LOGS` storage is unavailable."
        ),
        "source_files": [
            "backend/homeguard/safety/coordinator.py",
            "backend/homeguard/persistence/safety_repository.py",
        ],
    },
    {
        "id": "auth_rbac",
        "title": "Parent Auth, TOTP & 8-Domain RBAC",
        "layer": "Security & Persistence",
        "status": "Implemented & Verified",
        "beginner_summary": (
            "Protects parent controls with strong passwords, two-factor QR authenticator setup, "
            "caregiver role boundaries, and password re-checks before sensitive actions."
        ),
        "technical_summary": (
            "Argon2id credentials, verified two-phase QR TOTP enrollment (`/totp/setup` -> "
            "`/totp/confirm`), CSRF headers, step-up TTL tokens (`<=5m`), and 8-domain RBAC."
        ),
        "why_exists": (
            "Keeps household routines, caregiver permissions, backups, and emergencies guarded."
        ),
        "interactions": "Guards every `/api/v1/*` endpoint via FastAPI dependencies.",
        "real_example": (
            "Caregivers cannot access `ROUTINE_MODIFY`, `CLEAR_EMERGENCY`, or backups."
        ),
        "safety_boundary": (
            "Zero passwords, hashes, TOTP secrets, or tokens ever appear in logs or exports."
        ),
        "source_files": [
            "backend/homeguard/api/auth.py",
            "backend/homeguard/security/rbac.py",
            "backend/homeguard/security/dependencies.py",
        ],
    },
    {
        "id": "sqlcipher_audit_recovery",
        "title": "SQLCipher Persistence, Audit Trail & Recovery",
        "layer": "Security & Persistence",
        "status": "Implemented & Verified",
        "beginner_summary": (
            "Stores household state inside an encrypted local database where safety logs "
            "cannot be erased and interrupted sessions recover cleanly after restarts."
        ),
        "technical_summary": (
            "AES-256 SQLCipher persistence serialized via `PrimaryWriterCoordinator` (WAL + "
            "`BEGIN IMMEDIATE`), append-only `AUDIT_LOGS` triggers, 3-gate "
            "`OperationalRecoveryCoordinator`, and scrubbed encrypted backups."
        ),
        "why_exists": (
            "Provides tamper-evident local storage and crash-safe startup reconciliation offline."
        ),
        "interactions": (
            "Every mutating repository executes `commit-before-side-effect` + immutable audits."
        ),
        "real_example": (
            "`trg_audit_logs_no_update` and `trg_audit_logs_no_delete` block SQL `AUDIT_LOGS`."
        ),
        "safety_boundary": (
            "Never falls back to plaintext SQLite; corrupt backups never overwrite valid data."
        ),
        "source_files": [
            "backend/homeguard/persistence/connection.py",
            "backend/homeguard/persistence/migrations.py",
            "backend/homeguard/orchestrator/recovery.py",
            "backend/homeguard/persistence/backup.py",
        ],
    },
]


@router.get("/experience/demo")
async def get_experience_demo_state(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return isolated ephemeral Experience Centre state and System Insights."""
    manager = _get_demo_manager(request)
    return await manager.get_state()


@router.post("/experience/demo/action")
async def run_experience_demo_action(
    payload: ExperienceActionRequest,
    request: Request,
    _session: AuthSession = Depends(require_csrf),  # noqa: B008
) -> dict[str, Any]:
    """Advance, pause, resume, or reset the isolated ephemeral Experience demo."""
    manager = _get_demo_manager(request)
    try:
        return await manager.perform_action(payload.action, utterance=payload.utterance)
    except ExperienceDemoError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/experience/architecture")
async def get_experience_architecture(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return interactive Architecture & Learning Centre module metadata."""
    guide = _get_guide_service(request)
    return {
        "modules": _ARCHITECTURE_MODULES,
        "verification_categories": [
            {
                "code": "SENSOR_VERIFIED",
                "label": "Sensor verified",
                "rule": "Requires explicit healthy sensor mapping rule",
            },
            {
                "code": "PARENT_VERIFIED",
                "label": "Parent verified",
                "rule": "Requires authenticated parent override",
            },
            {
                "code": "CHILD_REPORTED",
                "label": "Child reported",
                "rule": "Spoken or button self-report only",
            },
            {
                "code": "DURATION_ELAPSED",
                "label": "Duration elapsed",
                "rule": "Timer expired without proof",
            },
            {
                "code": "UNVERIFIED",
                "label": "Unverified",
                "rule": "Pending or unresolved",
            },
        ],
        "grounded_docs": guide.loaded_doc_paths,
        "physical_hardware_note": (
            "SimulatorAdapter and SimulatedSTTProvider are active by default. Physical "
            "SwitchBot hardware integration remains deferred behind DoorAdapterPort pending "
            "client model & credentials."
        ),
    }


@router.post("/guide/ask")
async def ask_homeguard_guide(
    payload: GuideAskRequest,
    request: Request,
    _session: AuthSession = Depends(require_csrf),  # noqa: B008
) -> dict[str, Any]:
    """Answer a product question via the local documentation-grounded HOMEGUARD Guide."""
    guide = _get_guide_service(request)
    manager = _get_demo_manager(request)
    demo_state = await manager.get_state()
    return guide.answer_question(
        question=payload.question,
        section=payload.section,
        skill_level=payload.skill_level,
        presentation_mode=payload.presentation_mode,
        demo_state=demo_state,
    )


class PublicDemoActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=2, max_length=64)


@router.post("/demo/actions")
async def run_public_demo_action(
    payload: PublicDemoActionRequest,
    request: Request,
    session: AuthSession = Depends(require_csrf),  # noqa: B008
) -> dict[str, Any]:
    """Execute interactive simulated triggers strictly inside an isolated demo session."""
    if not session.is_demo:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Interactive demo triggers are only available inside a demo session.",
        )
    try:
        return await PublicDemoManager.execute_sandbox_action(
            demo_app=request.app,
            action=payload.action,
            session=session,
        )
    except PublicDemoError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
