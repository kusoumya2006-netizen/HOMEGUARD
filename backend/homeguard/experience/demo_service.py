"""Isolated ephemeral Experience Centre demo sandbox reusing core HOMEGUARD services."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from speech_worker import SpeechWorkerService

from homeguard.adapters.ai import DeterministicIntentClassifier
from homeguard.adapters.button import ButtonSimulator
from homeguard.adapters.door import SimulatorAdapter
from homeguard.adapters.door.models import AdapterHealthReport
from homeguard.adapters.speech import (
    LocalAudioPlaybackAdapter,
    PreCachedAudioBank,
    SimulatedAudioDeviceDriver,
    SimulatedSTTProvider,
    SimulatedTTSProvider,
)
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import CaregiverPolicySettings, TaskDefaultsSettings
from homeguard.domain.enums import (
    ArrivalStatus,
    EnvironmentMode,
    FsmState,
    Role,
    VerificationStatus,
)
from homeguard.experience.virtual_lab import (
    VirtualAiphoneError,
    VirtualAiphoneSimulator,
    build_virtual_event,
)
from homeguard.orchestrator import ArrivalController
from homeguard.persistence import (
    AuthRepository,
    DoorEventRepository,
    PrimaryWriterCoordinator,
    ReminderRepository,
    SafetyRepository,
    SessionRepository,
    apply_migrations,
    open_encrypted_connection,
)
from homeguard.persistence.keys import DevLocalKeyProvider
from homeguard.safety import SafetyCoordinator
from homeguard.tasks import (
    DeterministicRoutineRunner,
    ReminderScheduler,
    VoiceTaskCoordinator,
    build_demo_task_specs,
)

logger = logging.getLogger(__name__)


class ExperienceDemoError(Exception):
    """Domain or state transition error raised inside the isolated Experience sandbox."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


class ExperienceDemoManager:
    """Interactive, resettable demo orchestrator over an isolated ephemeral SQLCipher workspace.

    Never reads or mutates the household's primary persistent database (`local_dev_data/`).
    Reuses HOMEGUARD's real deterministic ArrivalController, SimulatorAdapter, SafetyCoordinator,
    ReminderScheduler, VoiceTaskCoordinator, and SessionRepository cleanly.
    """

    def __init__(self, *, repo_root: Path | None = None) -> None:
        self._repo_root = repo_root or Path(__file__).resolve().parents[3]
        self._lock = asyncio.Lock()
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._db_path: Path | None = None
        self._demo_paused_by_ui: bool = False
        self._stage_counter: int = 0
        self._history: list[dict[str, Any]] = []
        self._fsm_transitions: list[dict[str, Any]] = []
        self._aiphone = VirtualAiphoneSimulator()
        self._switchbot_locked: bool = True
        self._virtual_hw_clock_ms: float = 1_000_000.0
        self._hw_events: list[dict[str, object]] = []

        self._session_repo: SessionRepository | None = None
        self._auth_repo: AuthRepository | None = None
        self._safety_repo: SafetyRepository | None = None
        self._door_adapter: SimulatorAdapter | None = None
        self._button_adapter: ButtonSimulator | None = None
        self._scheduler: ReminderScheduler | None = None
        self._controller: ArrivalController | None = None
        self._safety: SafetyCoordinator | None = None
        self._stt_provider: SimulatedSTTProvider | None = None
        self._voice: VoiceTaskCoordinator | None = None

    async def _ensure_initialized(self) -> None:
        if self._controller is not None and self._temp_dir is not None:
            return
        await self._rebuild_sandbox(initial_note="Isolated Experience sandbox initialized.")

    async def close(self) -> None:
        """Stop adapters and remove ephemeral sandbox workspace safely."""
        async with self._lock:
            await self._teardown_unlocked()

    async def _teardown_unlocked(self) -> None:
        if self._controller is not None:
            with suppress(Exception):
                self._controller.detach_adapters()
        if self._button_adapter is not None:
            with suppress(Exception):
                await self._button_adapter.stop()
        if self._door_adapter is not None:
            with suppress(Exception):
                await self._door_adapter.stop()
        self._controller = None
        self._safety = None
        self._voice = None
        self._scheduler = None
        self._door_adapter = None
        self._button_adapter = None
        self._stt_provider = None
        self._session_repo = None
        self._auth_repo = None
        self._safety_repo = None
        self._db_path = None
        if self._temp_dir is not None:
            with suppress(Exception):
                self._temp_dir.cleanup()
            self._temp_dir = None

    async def _rebuild_sandbox(self, *, initial_note: str) -> None:
        await self._teardown_unlocked()
        temp_ctx = tempfile.TemporaryDirectory(prefix="homeguard-exp-demo-")
        root = Path(temp_ctx.name)
        root.chmod(0o700)
        db_path = root / "experience_demo.db"

        key_provider = DevLocalKeyProvider(
            environment=EnvironmentMode.DEVELOPMENT,
            primary_dek=os.urandom(32),
            backup_master_key=os.urandom(32),
        )
        coordinator = PrimaryWriterCoordinator()
        conn = open_encrypted_connection(
            db_path,
            key_provider.get_primary_dek(),
            create_incremental_vacuum=True,
        )
        try:
            apply_migrations(conn)
        finally:
            conn.close()

        session_repo = SessionRepository(
            db_path=db_path,
            key_provider=key_provider,
            writer_coordinator=coordinator,
        )
        auth_repo = AuthRepository(
            db_path=db_path,
            key_provider=key_provider,
            writer_coordinator=coordinator,
        )
        safety_repo = SafetyRepository(
            db_path=db_path,
            key_provider=key_provider,
            writer_coordinator=coordinator,
        )
        door_repo = DoorEventRepository(
            db_path=db_path,
            key_provider=key_provider,
            writer_coordinator=coordinator,
        )
        reminder_repo = ReminderRepository(
            db_path=db_path,
            key_provider=key_provider,
            writer_coordinator=coordinator,
        )

        demo_specs = build_demo_task_specs(TaskDefaultsSettings().demo_routine_steps)
        routine_runner = DeterministicRoutineRunner(session_repo, demo_tasks=demo_specs)
        fixture_audio_dir = self._repo_root / "tests" / "fixtures" / "audio"
        audio_bank = PreCachedAudioBank(
            fixture_audio_dir if fixture_audio_dir.is_dir() else None
        )
        audio_device = SimulatedAudioDeviceDriver()
        stt_provider = SimulatedSTTProvider()
        playback = LocalAudioPlaybackAdapter(
            wav_bank=audio_bank,
            tts_provider=SimulatedTTSProvider(),
            audio_device=audio_device,
        )
        speech_worker = SpeechWorkerService(
            stt_provider=stt_provider,
            playback_port=playback,
            intent_provider=DeterministicIntentClassifier(),
            device_port=audio_device,
            zero_transcript_mode=True,
            retain_emergency_trigger_phrase_opt_in=False,
        )
        scheduler = ReminderScheduler(
            reminder_repository=reminder_repo,
            session_repository=session_repo,
        )
        controller = ArrivalController(
            repository=session_repo,
            routine_runner=routine_runner,
            prompt_player=playback,
            caregiver_policy=CaregiverPolicySettings(),
            enforce_sensor_freshness=True,
        )
        safety = SafetyCoordinator(
            repository=safety_repo,
            prompt_player=playback,
            context_provider=controller.get_safety_context,
            on_fsm_update=controller.update_ram_fsm_state,
            on_emergency_cleared=controller.on_emergency_cleared,
            on_help_requested=lambda sid, ts: scheduler.pause_for_help(
                session_id=sid, paused_at_utc=ts
            ),
            on_help_resolved=lambda sid, ts: scheduler.resume_after_help(
                session_id=sid, resumed_at_utc=ts
            ),
            caregiver_policy=CaregiverPolicySettings(),
        )
        controller.attach_safety_coordinator(safety)
        controller.initialize()
        scheduler.reconcile_startup()

        door_adapter = SimulatorAdapter(
            adapter_id="experience-sim-door-1",
            debounce_ms=500,
            cooldown_seconds=0.0,
            heartbeat_timeout_seconds=300.0,
            repository=door_repo,
        )
        button_adapter = ButtonSimulator(long_press_threshold_ms=3000.0)
        controller.attach_door_adapter(door_adapter)
        controller.attach_button_adapter(button_adapter)
        await door_adapter.start()
        await button_adapter.start()

        voice = VoiceTaskCoordinator(
            arrival_controller=controller,
            speech_worker=speech_worker,
            safety_coordinator=safety,
        )

        self._temp_dir = temp_ctx
        self._db_path = db_path
        self._session_repo = session_repo
        self._auth_repo = auth_repo
        self._safety_repo = safety_repo
        self._door_adapter = door_adapter
        self._button_adapter = button_adapter
        self._scheduler = scheduler
        self._controller = controller
        self._safety = safety
        self._stt_provider = stt_provider
        self._voice = voice
        self._demo_paused_by_ui = False
        self._aiphone = VirtualAiphoneSimulator()
        self._switchbot_locked = True
        self._virtual_hw_clock_ms = 1_000_000.0
        self._hw_events = [
            build_virtual_event(
                event_source="SIMULATED · Virtual Hardware Lab",
                adapter_status="HEALTHY / IDLE",
                processing_result="Initialized virtual SwitchBot & Aiphone simulators.",
                fsm_transition="IDLE (sandbox ready)",
            ).to_dict()
        ]
        self._stage_counter = 1
        self._history = [
            {
                "index": 1,
                "stage_key": "sandbox_ready",
                "title": "Ephemeral sandbox ready",
                "what_happened": initial_note,
                "component": "ExperienceDemoManager + SimulatorAdapter",
                "state_change": "IDLE (isolated sandbox DB initialized)",
                "why_decision": (
                    "Experience Centre runs on a disposable temporary SQLCipher database so real "
                    "household records, credentials, and audit trails are never altered."
                ),
                "next_step": "Trigger a simulated front-door opening to start an arrival workflow.",
                "fsm_state": FsmState.IDLE.value,
                "arrival_status": None,
                "timestamp_utc": datetime.now(tz=UTC).isoformat(),
            }
        ]
        self._fsm_transitions = [
            {
                "from_state": None,
                "to_state": FsmState.IDLE.value,
                "trigger": "sandbox_init",
                "timestamp_utc": datetime.now(tz=UTC).isoformat(),
            }
        ]

    async def get_state(self) -> dict[str, Any]:
        """Return full isolated demo state, stage explanations, and System Insights."""
        async with self._lock:
            await self._ensure_initialized()
            return await self._snapshot_unlocked()

    async def perform_action(
        self,
        action: str,
        *,
        utterance: str | None = None,
    ) -> dict[str, Any]:
        """Execute a deterministic action in the isolated Experience sandbox."""
        clean_action = action.strip().lower()
        async with self._lock:
            if clean_action == "reset":
                await self._rebuild_sandbox(
                    initial_note="Sandbox completely reset to a fresh ephemeral SQLCipher database."
                )
                return await self._snapshot_unlocked()

            await self._ensure_initialized()
            assert self._controller is not None
            assert self._safety is not None
            assert self._door_adapter is not None
            assert self._button_adapter is not None
            assert self._session_repo is not None
            assert self._voice is not None
            assert self._stt_provider is not None
            assert self._scheduler is not None

            if clean_action == "pause_demo":
                self._demo_paused_by_ui = True
                status_view = await self._controller.get_status()
                self._record_stage(
                    stage_key="demo_paused",
                    title="Walkthrough paused",
                    what_happened="Demo walkthrough was paused cleanly without dropping state.",
                    component="ExperienceDemoManager",
                    state_change=f"Walkthrough paused at {status_view.fsm_state.value}",
                    why_decision=(
                        "Evaluators can pause at any point to examine FSM state, verification "
                        "categories, or System Insights before resuming."
                    ),
                    next_step="Select Resume Demo or Reset Sandbox when ready.",
                    fsm_state=status_view.fsm_state.value,
                    arrival_status=(
                        status_view.session.arrival_status.value if status_view.session else None
                    ),
                )
                return await self._snapshot_unlocked()

            if clean_action == "resume_demo":
                self._demo_paused_by_ui = False
                status_view = await self._controller.get_status()
                self._record_stage(
                    stage_key="demo_resumed",
                    title="Walkthrough resumed",
                    what_happened="Demo walkthrough resumed from persisted sandbox state.",
                    component="ExperienceDemoManager",
                    state_change=f"Walkthrough active at {status_view.fsm_state.value}",
                    why_decision="All transitions continue from durable SQLCipher sandbox state.",
                    next_step="Run the next workflow stage.",
                    fsm_state=status_view.fsm_state.value,
                    arrival_status=(
                        status_view.session.arrival_status.value if status_view.session else None
                    ),
                )
                return await self._snapshot_unlocked()

            if clean_action == "restart_demo":
                await self._rebuild_sandbox(
                    initial_note="Demo restarted with a fresh arrival session and clean history."
                )
                return await self._snapshot_unlocked()

            if self._demo_paused_by_ui:
                raise ExperienceDemoError(
                    "Demo is paused. Resume the demo before running another workflow step.",
                    status_code=409,
                )

            before_view = await self._controller.get_status()
            prev_fsm = before_view.fsm_state.value

            if clean_action == "door_open":
                health = await self._door_adapter.health_check()
                if not health.connected:
                    raise ExperienceDemoError(
                        "Simulated door adapter is OFFLINE. Restore connectivity with Send "
                        "Heartbeat first — offline sensors never establish SENSOR_VERIFIED.",
                        status_code=503,
                    )
                await self._door_adapter.trigger_door_open(
                    external_event_id=f"exp-open-{uuid.uuid4().hex[:8]}"
                )
                after = await self._controller.get_status()
                self._record_transition(prev_fsm, after.fsm_state.value, "door_open")
                self._record_stage(
                    stage_key="door_open",
                    title="Front door opening detected",
                    what_happened="Simulated door sensor emitted a canonical DOOR_OPENED event.",
                    component="SimulatorAdapter -> ConditioningPipeline -> ArrivalController",
                    state_change="IDLE -> ARRIVAL_CONFIRMATION (DOOR_OPEN_DETECTED)",
                    why_decision=(
                        "Opening the door starts an arrival session safely while refusing to "
                        "assume who entered — identity_verified stays False."
                    ),
                    next_step="Simulate child self check-in or direct parent confirmation.",
                    fsm_state=after.fsm_state.value,
                    arrival_status=ArrivalStatus.DOOR_OPEN_DETECTED.value,
                )

            elif clean_action == "child_checkin":
                if (
                    before_view.session is None
                    or before_view.fsm_state != FsmState.ARRIVAL_CONFIRMATION
                ):
                    raise ExperienceDemoError(
                        "Trigger a door opening first so an unconfirmed arrival is waiting.",
                        status_code=409,
                    )
                await self._controller.confirm_arrival_by_child(
                    session_id=before_view.session.id,
                    origin_key=f"exp-child-{uuid.uuid4().hex[:8]}",
                )
                after = await self._controller.get_status(session_id=before_view.session.id)
                self._record_transition(prev_fsm, after.fsm_state.value, "child_checkin")
                self._record_stage(
                    stage_key="child_checkin",
                    title="Child check-in received (identity unverified)",
                    what_happened="Child indicated they arrived, entering guided routine prompts.",
                    component="ArrivalController",
                    state_change="ARRIVAL_CONFIRMATION -> SESSION_ACTIVE (CHILD_SELF_CONFIRMED)",
                    why_decision=(
                        "Child check-in begins helpful routine guidance without elevating identity "
                        "trust. Parent dashboard still marks arrival as identity not verified."
                    ),
                    next_step="Confirm arrival as parent, or progress through a routine step.",
                    fsm_state=after.fsm_state.value,
                    arrival_status=ArrivalStatus.CHILD_SELF_CONFIRMED.value,
                )

            elif clean_action == "parent_verify":
                if before_view.session is None or before_view.fsm_state not in (
                    FsmState.ARRIVAL_CONFIRMATION,
                    FsmState.SESSION_ACTIVE,
                ):
                    raise ExperienceDemoError(
                        "An active arrival session is required before parent confirmation.",
                        status_code=409,
                    )
                await self._controller.confirm_arrival_by_parent(
                    session_id=before_view.session.id,
                    actor_id="demo-parent-1",
                    actor_role=Role.ADMIN_PARENT,
                    origin_key=f"exp-parent-{uuid.uuid4().hex[:8]}",
                )
                after = await self._controller.get_status(session_id=before_view.session.id)
                self._record_transition(prev_fsm, after.fsm_state.value, "parent_verify")
                self._record_stage(
                    stage_key="parent_verify",
                    title="Arrival authoritatively confirmed by parent",
                    what_happened="Parent explicitly confirmed child arrival inside the session.",
                    component="ArrivalController + SessionRepository (SQLCipher)",
                    state_change=f"{prev_fsm} -> {after.fsm_state.value} (PARENT_CONFIRMED)",
                    why_decision=(
                        "Only an authenticated ADMIN_PARENT or authorized CAREGIVER can establish "
                        "identity_verified = True; voice or door sensors never can."
                    ),
                    next_step=(
                        "Progress through routine steps (voice child report or parent verify)."
                    ),
                    fsm_state=after.fsm_state.value,
                    arrival_status=ArrivalStatus.PARENT_CONFIRMED.value,
                )

            elif clean_action in ("voice_complete_task", "child_report_task", "voice_turn"):
                if before_view.session is None or before_view.fsm_state not in (
                    FsmState.SESSION_ACTIVE,
                    FsmState.TASK_PROMPTING,
                    FsmState.AWAITING_COMPLETION,
                    FsmState.REMINDER_COOLDOWN,
                ):
                    raise ExperienceDemoError(
                        "Activate a routine session first before progressing routine tasks.",
                        status_code=409,
                    )
                if clean_action in ("voice_complete_task", "voice_turn"):
                    spoken_phrase = (utterance or "yes I finished it").strip()
                    self._stt_provider.queue_transcript(spoken_phrase, confidence=0.93)
                    outcome = await self._voice.process_voice_turn(
                        b"\x11\x22" * 320,
                        session_id=before_view.session.id,
                    )
                    after = await self._controller.get_status(session_id=before_view.session.id)
                    self._record_transition(prev_fsm, after.fsm_state.value, clean_action)
                    if outcome.status == "child_reported_completed":
                        next_action = (
                            "Continue next task or verify as parent."
                            if after.fsm_state != FsmState.IDLE
                            else "All routine steps complete! Restart demo or inspect Insights."
                        )
                        self._record_stage(
                            stage_key="voice_task_completed",
                            title=f"Voice report recorded: {outcome.step_title or 'Step'}",
                            what_happened=(
                                "Simulated STT processed child reply in RAM, classified intent "
                                "deterministically, zeroized buffer, and saved CHILD_REPORTED."
                            ),
                            component=(
                                "VoiceTaskCoordinator -> SpeechWorkerService -> "
                                "ArrivalController"
                            ),
                            state_change=(
                                f"Step '{outcome.step_title}' -> CHILD_REPORTED "
                                f"({after.fsm_state.value})"
                            ),
                            why_decision=(
                                "Voice confirmation records strictly CHILD_REPORTED, never "
                                "SENSOR_VERIFIED or PARENT_VERIFIED, and audio never persists."
                            ),
                            next_step=next_action,
                            fsm_state=after.fsm_state.value,
                            arrival_status=(
                                after.session.arrival_status.value if after.session else None
                            ),
                        )
                    else:
                        self._record_stage(
                            stage_key="voice_clarification",
                            title="Voice response kept task pending",
                            what_happened=(
                                f"Voice turn outcome '{outcome.status}' did not advance step "
                                "completion; audio buffer zeroized."
                            ),
                            component="VoiceTaskCoordinator -> SpeechWorkerService",
                            state_change=f"Task remained pending ({after.fsm_state.value})",
                            why_decision=(
                                "Ambiguous, negative, or silent utterances never guess completion; "
                                "HOMEGUARD gently prompts again."
                            ),
                            next_step="Try a positive voice confirmation or parent override.",
                            fsm_state=after.fsm_state.value,
                            arrival_status=(
                                after.session.arrival_status.value if after.session else None
                            ),
                        )
                else:
                    step = before_view.current_step
                    if step is None:
                        raise ExperienceDemoError("No pending step left in the active session.")
                    await self._controller.report_task_completed(
                        session_id=before_view.session.id,
                        origin_key=f"exp-child-step-{uuid.uuid4().hex[:8]}",
                    )
                    after = await self._controller.get_status(session_id=before_view.session.id)
                    self._record_transition(prev_fsm, after.fsm_state.value, "child_report_task")
                    self._record_stage(
                        stage_key="child_report_task",
                        title=f"Child reported step: {step.title}",
                        what_happened=f"Child reported completion of '{step.title}'.",
                        component="ArrivalController -> DeterministicRoutineRunner",
                        state_change=(
                            f"Step '{step.title}' -> CHILD_REPORTED ({after.fsm_state.value})"
                        ),
                        why_decision=(
                            "Child self-reports advance the routine prompt while distinguishing "
                            "unverified child claims from parent or sensor proof."
                        ),
                        next_step=(
                            "Verify remaining steps or restart sandbox."
                            if after.fsm_state == FsmState.IDLE
                            else "Proceed to the next routine step or parent-verify this step."
                        ),
                        fsm_state=after.fsm_state.value,
                        arrival_status=(
                            after.session.arrival_status.value if after.session else None
                        ),
                    )

            elif clean_action in ("parent_verify_task", "duration_elapsed_step"):
                if before_view.session is None or before_view.current_step is None:
                    raise ExperienceDemoError("No pending routine step is active to verify.")
                step = before_view.current_step
                if clean_action == "duration_elapsed_step":
                    await self._controller.complete_duration_elapsed_step(
                        step_id=step.id,
                        elapsed_seconds=180.0,
                        required_duration_seconds=180.0,
                        session_id=before_view.session.id,
                        origin_key=f"exp-dur-{uuid.uuid4().hex[:8]}",
                    )
                    after = await self._controller.get_status(session_id=before_view.session.id)
                    self._record_transition(prev_fsm, after.fsm_state.value, clean_action)
                    self._record_stage(
                        stage_key="duration_elapsed_step",
                        title=f"Timer elapsed on: {step.title}",
                        what_happened=f"Step timer elapsed for '{step.title}'.",
                        component="ReminderScheduler -> ArrivalController",
                        state_change=(
                            f"Step '{step.title}' -> DURATION_ELAPSED ({after.fsm_state.value})"
                        ),
                        why_decision=(
                            "An expiring timer explicitly logs DURATION_ELAPSED — it never "
                            "fabricates SENSOR_VERIFIED or physical completion."
                        ),
                        next_step="Continue routine steps or verify manually as parent.",
                        fsm_state=after.fsm_state.value,
                        arrival_status=(
                            after.session.arrival_status.value if after.session else None
                        ),
                    )
                else:
                    res = await asyncio.to_thread(
                        self._session_repo.override_step_by_parent,
                        session_id=before_view.session.id,
                        step_id=step.id,
                        verification_status=VerificationStatus.PARENT_VERIFIED,
                        reason="experience_parent_verify",
                        actor_id="demo-parent-1",
                        actor_role=Role.ADMIN_PARENT,
                        source_ip="127.0.0.1",
                    )
                    self._controller.sync_persisted_session_state(
                        session_id=res.session.id,
                        fsm_state=res.session.fsm_state,
                        ended=res.session_completed,
                    )
                    self._scheduler.cancel_step_or_session(
                        session_id=res.session.id,
                        step_id=None if res.session_completed else step.id,
                    )
                    after = await self._controller.get_status(session_id=before_view.session.id)
                    self._record_transition(prev_fsm, after.fsm_state.value, "parent_verify_task")
                    self._record_stage(
                        stage_key="parent_verify_task",
                        title=f"Parent verified: {step.title}",
                        what_happened=f"Parent verified completion of '{step.title}'.",
                        component="SessionRepository -> ArrivalController",
                        state_change=(
                            f"Step '{step.title}' -> PARENT_VERIFIED ({after.fsm_state.value})"
                        ),
                        why_decision=(
                            "Explicit parent verification records authoritative PARENT_VERIFIED "
                            "provenance and completes the session when all steps finish."
                        ),
                        next_step=(
                            "Session complete! Inspect System Insights or reset sandbox."
                            if res.session_completed
                            else "Proceed to the next pending task step."
                        ),
                        fsm_state=after.fsm_state.value,
                        arrival_status=(
                            after.session.arrival_status.value if after.session else None
                        ),
                    )

            elif clean_action == "request_help":
                try:
                    help_res = await self._safety.request_help(
                        reason="experience_demo_help"
                    )
                except Exception as exc:
                    raise ExperienceDemoError(str(exc), status_code=409) from exc
                after = await self._controller.get_status(session_id=help_res.session_id)
                self._record_transition(prev_fsm, after.fsm_state.value, "request_help")
                self._record_stage(
                    stage_key="help_requested",
                    title="Child help request paused routine",
                    what_happened="Help request paused routine and reminder timers cleanly.",
                    component="SafetyCoordinator -> ReminderScheduler",
                    state_change=f"{prev_fsm} -> HELP_INTERRUPT (routine paused)",
                    why_decision=(
                        "Child confusion or requests for assistance pause nagging reminders and "
                        "deliver safe static/FAQ guidance."
                    ),
                    next_step="Resolve Help to resume the routine at the exact paused step.",
                    fsm_state=after.fsm_state.value,
                    arrival_status=after.session.arrival_status.value if after.session else None,
                )

            elif clean_action == "resolve_help":
                try:
                    updated = await self._safety.resolve_help(
                        origin_key=f"exp-help-res-{uuid.uuid4().hex[:8]}"
                    )
                except Exception as exc:
                    raise ExperienceDemoError(str(exc), status_code=409) from exc
                after = await self._controller.get_status(session_id=updated.id)
                self._record_transition(prev_fsm, after.fsm_state.value, "resolve_help")
                self._record_stage(
                    stage_key="help_resolved",
                    title="Help resolved & routine resumed",
                    what_happened="Help state cleared cleanly and active routine step resumed.",
                    component="SafetyCoordinator -> ReminderScheduler",
                    state_change="HELP_INTERRUPT -> SESSION_ACTIVE",
                    why_decision="Remaining step duration resumes safely without skipping tasks.",
                    next_step="Complete remaining routine steps or test Emergency handling.",
                    fsm_state=after.fsm_state.value,
                    arrival_status=after.session.arrival_status.value if after.session else None,
                )

            elif clean_action == "trigger_emergency":
                await self._button_adapter.press_emergency_long_press(3400.0)
                after = await self._controller.get_status()
                self._record_transition(prev_fsm, after.fsm_state.value, "trigger_emergency")
                self._record_stage(
                    stage_key="emergency_active",
                    title="Emergency fast path activated (EMERGENCY_ACTIVE)",
                    what_happened=(
                        "Simulated 3.4s physical button hold preempted routine state immediately."
                    ),
                    component="ButtonSimulator -> ArrivalController -> SafetyCoordinator",
                    state_change=f"{prev_fsm} -> EMERGENCY_ACTIVE",
                    why_decision=(
                        "Physical long-press emergency operates deterministically and works even "
                        "without LLM/ASR or when storage degrades."
                    ),
                    next_step="Acknowledge alarm (silences alert only), then Clear as Parent.",
                    fsm_state=after.fsm_state.value,
                    arrival_status=after.session.arrival_status.value if after.session else None,
                )

            elif clean_action == "acknowledge_emergency":
                try:
                    snap = await self._safety.acknowledge_emergency(
                        actor_id="demo-parent-1",
                        actor_role=Role.ADMIN_PARENT,
                    )
                except Exception as exc:
                    raise ExperienceDemoError(str(exc), status_code=409) from exc
                self._record_stage(
                    stage_key="emergency_acknowledged",
                    title="Emergency alarm silenced (EMERGENCY_ACTIVE remains active)",
                    what_happened="Parent acknowledged the alert to silence audio alarm only.",
                    component="SafetyCoordinator",
                    state_change="alarm_silenced=True; fsm_state remains EMERGENCY_ACTIVE",
                    why_decision=(
                        "Acknowledgement prevents false clearance: explicit step-up parent "
                        "authorization is still mandatory to clear EMERGENCY_ACTIVE."
                    ),
                    next_step="Perform Parent Clear Emergency to restore IDLE safely.",
                    fsm_state=snap.fsm_state.value,
                    arrival_status=(
                        before_view.session.arrival_status.value if before_view.session else None
                    ),
                )

            elif clean_action == "clear_emergency":
                try:
                    snap = await self._safety.clear_emergency(
                        actor_id="demo-parent-1",
                        actor_role=Role.ADMIN_PARENT,
                        origin_key=f"exp-clear-{uuid.uuid4().hex[:8]}",
                    )
                except Exception as exc:
                    raise ExperienceDemoError(str(exc), status_code=409) from exc
                after = await self._controller.get_status()
                self._record_transition(prev_fsm, after.fsm_state.value, "clear_emergency")
                self._record_stage(
                    stage_key="emergency_cleared",
                    title="Emergency cleared by parent with durable audit",
                    what_happened="Emergency cleared and CLEAR_EMERGENCY written to AUDIT_LOGS.",
                    component="SafetyCoordinator -> SafetyRepository (SQLCipher)",
                    state_change=f"EMERGENCY_ACTIVE -> {snap.fsm_state.value}",
                    why_decision=(
                        "Emergency clearance requires durable AUDIT_LOGS persistence and "
                        "step-up ADMIN_PARENT authorization."
                    ),
                    next_step="Sandbox is safe; start a new arrival or reset sandbox.",
                    fsm_state=after.fsm_state.value,
                    arrival_status=after.session.arrival_status.value if after.session else None,
                )

            elif clean_action == "disconnect_adapter":
                self._door_adapter.disconnect(error_code="DEMO_ADAPTER_DISCONNECTED")
                status_view = await self._controller.get_status()
                self._record_stage(
                    stage_key="adapter_offline",
                    title="Door adapter disconnected (Fail-Closed OFFLINE)",
                    what_happened="Simulated adapter disconnected; health dropped to OFFLINE.",
                    component="SimulatorAdapter -> AdapterHeartbeatWatchdog",
                    state_change="door_adapter: HEALTHY -> OFFLINE",
                    why_decision=(
                        "Disconnected or stale sensors reject non-heartbeat door events (HTTP 503) "
                        "and can never establish SENSOR_VERIFIED."
                    ),
                    next_step="Run Send Heartbeat to recover adapter connectivity.",
                    fsm_state=status_view.fsm_state.value,
                    arrival_status=(
                        status_view.session.arrival_status.value if status_view.session else None
                    ),
                )

            elif clean_action == "heartbeat_adapter":
                await self._door_adapter.emit_heartbeat()
                status_view = await self._controller.get_status()
                self._record_stage(
                    stage_key="adapter_recovered",
                    title="Door adapter heartbeat restored (HEALTHY)",
                    what_happened="Explicit adapter heartbeat succeeded.",
                    component="SimulatorAdapter -> AdapterHeartbeatWatchdog",
                    state_change="door_adapter: OFFLINE -> HEALTHY",
                    why_decision="Only fresh explicit heartbeats restore adapter readiness.",
                    next_step="Trigger a simulated door opening or inspect System Insights.",
                    fsm_state=status_view.fsm_state.value,
                    arrival_status=(
                        status_view.session.arrival_status.value if status_view.session else None
                    ),
                )

            elif clean_action.startswith("aiphone_"):
                try:
                    new_state, note = self._aiphone.apply_action(clean_action)
                except VirtualAiphoneError as exc:
                    raise ExperienceDemoError(str(exc), status_code=409) from exc
                self._hw_events.append(
                    build_virtual_event(
                        event_source="SIMULATED · Aiphone JQ-1ME",
                        adapter_status=new_state.value,
                        processing_result=note,
                        fsm_transition="NONE (Intercom isolated from Arrival FSM)",
                    ).to_dict()
                )
                status_view = await self._controller.get_status()
                self._record_stage(
                    stage_key=clean_action,
                    title=f"Virtual Aiphone: {new_state.value}",
                    what_happened=note,
                    component="VirtualAiphoneSimulator (SIMULATED, separate from FSM)",
                    state_change=f"Aiphone station -> {new_state.value}",
                    why_decision=(
                        "Intercom call events stay isolated from DoorAdapterPort and never "
                        "advance Arrival FSM or establish child identity."
                    ),
                    next_step="Inspect the Virtual Hardware Lab trace or test SwitchBot events.",
                    fsm_state=status_view.fsm_state.value,
                    arrival_status=(
                        status_view.session.arrival_status.value if status_view.session else None
                    ),
                )

            elif clean_action in (
                "switchbot_lock",
                "switchbot_unlock",
                "switchbot_door_open",
                "switchbot_door_close",
                "switchbot_disconnect",
                "switchbot_heartbeat_timeout",
                "switchbot_recover",
            ):
                await self._handle_switchbot_action(clean_action, prev_fsm=prev_fsm)

            else:
                raise ExperienceDemoError(
                    f"Unsupported Experience demo action: '{action}'.",
                    status_code=422,
                )

            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={"outcome": "succeeded"},
            )
            return await self._snapshot_unlocked()

    async def _handle_switchbot_action(self, clean_action: str, *, prev_fsm: str) -> None:
        assert self._door_adapter is not None
        assert self._controller is not None

        if clean_action == "switchbot_disconnect":
            self._door_adapter.disconnect(error_code="SWITCHBOT_DISCONNECTED")
            health = await self._door_adapter.health_check()
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Lock",
                    adapter_status=f"{health.health_state.value} (DISCONNECTED)",
                    processing_result="Adapter disconnected; non-heartbeat events fail closed.",
                    fsm_transition="NONE (adapter offline)",
                ).to_dict()
            )
            status_view = await self._controller.get_status()
            self._record_stage(
                stage_key=clean_action,
                title="Virtual SwitchBot disconnected (Fail-Closed)",
                what_happened="Simulated SwitchBot link disconnected cleanly.",
                component="SimulatorAdapter -> AdapterHeartbeatWatchdog",
                state_change=f"door_adapter -> {health.health_state.value}",
                why_decision="Offline door adapters never verify tasks or open sessions.",
                next_step="Test offline event rejection or restore via Recover Heartbeat.",
                fsm_state=status_view.fsm_state.value,
                arrival_status=(
                    status_view.session.arrival_status.value if status_view.session else None
                ),
            )
            return

        if clean_action == "switchbot_heartbeat_timeout":
            health = await self._door_adapter.simulate_heartbeat_timeout()
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Lock",
                    adapter_status=f"{health.health_state.value} (HEARTBEAT_TIMEOUT)",
                    processing_result="Watchdog heartbeat expired (>300s); adapter OFFLINE.",
                    fsm_transition="NONE (heartbeat timeout)",
                ).to_dict()
            )
            status_view = await self._controller.get_status()
            self._record_stage(
                stage_key=clean_action,
                title="Virtual SwitchBot heartbeat timeout (OFFLINE)",
                what_happened="Heartbeat watchdog exceeded 300s and entered OFFLINE.",
                component="SimulatorAdapter -> AdapterHeartbeatWatchdog",
                state_change="door_adapter -> OFFLINE (HEARTBEAT_TIMEOUT)",
                why_decision="Stale sensor heartbeats must fail closed rather than trust events.",
                next_step="Use Recover Heartbeat to restore HEALTHY adapter state.",
                fsm_state=status_view.fsm_state.value,
                arrival_status=(
                    status_view.session.arrival_status.value if status_view.session else None
                ),
            )
            return

        if clean_action == "switchbot_recover":
            await self._door_adapter.emit_heartbeat()
            health = await self._door_adapter.health_check()
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Lock",
                    adapter_status=f"{health.health_state.value} (CONNECTED)",
                    processing_result="Explicit heartbeat accepted; DoorAdapterPort HEALTHY.",
                    fsm_transition="NONE (heartbeat recovery)",
                ).to_dict()
            )
            status_view = await self._controller.get_status()
            self._record_stage(
                stage_key=clean_action,
                title="Virtual SwitchBot recovered (HEALTHY)",
                what_happened="Simulated SwitchBot heartbeat restored DoorAdapterPort.",
                component="SimulatorAdapter -> AdapterHeartbeatWatchdog",
                state_change="door_adapter -> HEALTHY",
                why_decision="Explicit heartbeats re-enable canonical door event ingestion.",
                next_step="Simulate Door Open or Lock/Unlock through DoorAdapterPort.",
                fsm_state=status_view.fsm_state.value,
                arrival_status=(
                    status_view.session.arrival_status.value if status_view.session else None
                ),
            )
            return

        health = await self._door_adapter.health_check()
        if not health.connected or health.health_state.value in ("OFFLINE", "STOPPED"):
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Lock",
                    adapter_status=f"{health.health_state.value} (DISCONNECTED)",
                    processing_result=(
                        f"REJECTED ({clean_action}): adapter offline — non-heartbeat refused"
                    ),
                    fsm_transition="NONE (blocked fail-closed)",
                ).to_dict()
            )
            raise ExperienceDemoError(
                "Virtual SwitchBot adapter is OFFLINE. Restore connectivity with Recover "
                "Heartbeat first — non-heartbeat events are refused (HTTP 503).",
                status_code=503,
            )

        if clean_action in ("switchbot_lock", "switchbot_unlock"):
            self._switchbot_locked = clean_action == "switchbot_lock"
            self._virtual_hw_clock_ms += 1000.0
            decision = await self._door_adapter.trigger_lock_changed(
                external_event_id=f"vhw-lock-{uuid.uuid4().hex[:8]}",
                now_ms=self._virtual_hw_clock_ms,
            )
            after = await self._controller.get_status()
            lock_label = "LOCKED" if self._switchbot_locked else "UNLOCKED"
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Lock",
                    adapter_status=f"{health.health_state.value} ({lock_label})",
                    processing_result=(
                        f"{decision.disposition.value}: LOCK_CHANGED via DoorAdapterPort "
                        "(never proves child identity)"
                    ),
                    fsm_transition=f"{prev_fsm} -> {after.fsm_state.value}",
                ).to_dict()
            )
            self._record_stage(
                stage_key=clean_action,
                title=f"Virtual SwitchBot: {lock_label}",
                what_happened=f"Simulated SwitchBot lock changed to {lock_label}.",
                component="SimulatorAdapter (DoorAdapterPort)",
                state_change=f"Lock -> {lock_label} ({decision.disposition.value})",
                why_decision=(
                    "Lock/unlock transitions never establish child identity or complete tasks."
                ),
                next_step="Simulate Door Open to start an arrival session via DoorAdapterPort.",
                fsm_state=after.fsm_state.value,
                arrival_status=(after.session.arrival_status.value if after.session else None),
            )
            return

        if clean_action == "switchbot_door_open":
            self._virtual_hw_clock_ms += 1000.0
            decision = await self._door_adapter.trigger_door_open(
                external_event_id=f"vhw-open-{uuid.uuid4().hex[:8]}",
                now_ms=self._virtual_hw_clock_ms,
            )
            after = await self._controller.get_status()
            self._record_transition(prev_fsm, after.fsm_state.value, "switchbot_door_open")
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Door Sensor",
                    adapter_status=f"{health.health_state.value} (OPEN)",
                    processing_result=(
                        f"{decision.disposition.value}: DOOR_OPENED via DoorAdapterPort"
                    ),
                    fsm_transition=f"{prev_fsm} -> {after.fsm_state.value}",
                ).to_dict()
            )
            self._record_stage(
                stage_key=clean_action,
                title="Virtual SwitchBot Door Open -> Arrival FSM",
                what_happened=(
                    "Simulated SwitchBot door sensor emitted DOOR_OPENED into DoorAdapterPort."
                ),
                component="SimulatorAdapter -> DoorEventConditioningPipeline -> ArrivalController",
                state_change=f"{prev_fsm} -> {after.fsm_state.value} (DOOR_OPEN_DETECTED)",
                why_decision=(
                    "Physical door opening initiates ARRIVAL_CONFIRMATION while leaving child "
                    "identity unverified."
                ),
                next_step="Continue in Live Product Demo or close the virtual door.",
                fsm_state=after.fsm_state.value,
                arrival_status=(after.session.arrival_status.value if after.session else None),
            )
            return

        if clean_action == "switchbot_door_close":
            self._virtual_hw_clock_ms += 1000.0
            decision = await self._door_adapter.trigger_door_close(
                external_event_id=f"vhw-close-{uuid.uuid4().hex[:8]}",
                now_ms=self._virtual_hw_clock_ms,
            )
            after = await self._controller.get_status()
            self._hw_events.append(
                build_virtual_event(
                    event_source="SIMULATED · SwitchBot Door Sensor",
                    adapter_status=f"{health.health_state.value} (CLOSED)",
                    processing_result=(
                        f"{decision.disposition.value}: DOOR_CLOSED via DoorAdapterPort"
                    ),
                    fsm_transition=f"{prev_fsm} -> {after.fsm_state.value}",
                ).to_dict()
            )
            self._record_stage(
                stage_key=clean_action,
                title="Virtual SwitchBot Door Closed",
                what_happened="Simulated SwitchBot door closed via DoorAdapterPort.",
                component="SimulatorAdapter -> DoorEventConditioningPipeline",
                state_change=f"Door -> CLOSED ({decision.disposition.value})",
                why_decision="Closing the door keeps any active arrival session intact.",
                next_step="Continue arrival or lock the simulated deadbolt.",
                fsm_state=after.fsm_state.value,
                arrival_status=(after.session.arrival_status.value if after.session else None),
            )

    def _record_transition(self, from_state: str, to_state: str, trigger: str) -> None:
        if from_state != to_state:
            self._fsm_transitions.append(
                {
                    "from_state": from_state,
                    "to_state": to_state,
                    "trigger": trigger,
                    "timestamp_utc": datetime.now(tz=UTC).isoformat(),
                }
            )

    def _record_stage(
        self,
        *,
        stage_key: str,
        title: str,
        what_happened: str,
        component: str,
        state_change: str,
        why_decision: str,
        next_step: str,
        fsm_state: str,
        arrival_status: str | None,
    ) -> None:
        self._stage_counter += 1
        self._history.append(
            {
                "index": self._stage_counter,
                "stage_key": stage_key,
                "title": title,
                "what_happened": what_happened,
                "component": component,
                "state_change": state_change,
                "why_decision": why_decision,
                "next_step": next_step,
                "fsm_state": fsm_state,
                "arrival_status": arrival_status,
                "timestamp_utc": datetime.now(tz=UTC).isoformat(),
            }
        )

    async def _snapshot_unlocked(self) -> dict[str, Any]:
        assert self._controller is not None
        assert self._safety is not None
        assert self._door_adapter is not None
        assert self._auth_repo is not None
        assert self._session_repo is not None

        status_view = await self._controller.get_status()
        safety_view = self._safety.get_state_view()
        door_health: AdapterHealthReport = await self._door_adapter.health_check()
        door_state = await self._door_adapter.get_door_state(self._door_adapter.default_door_id)
        audits = await asyncio.to_thread(self._auth_repo.list_audit_logs, limit=30)

        steps_payload: list[dict[str, Any]] = []
        completed_map = {c.step_id: c for c in status_view.completed_steps}
        for spec in status_view.routine_steps:
            done_rec = completed_map.get(spec.id)
            if done_rec is not None:
                step_state = "completed"
                v_status = done_rec.verification_status.value
                completed_at = str(done_rec.completed_at_utc)
            elif status_view.current_step and status_view.current_step.id == spec.id:
                step_state = "active"
                v_status = None
                completed_at = None
            else:
                step_state = "pending"
                v_status = None
                completed_at = None
            steps_payload.append(
                {
                    "step_id": spec.id,
                    "step_order": spec.step_order,
                    "title": spec.title,
                    "prompt_template": spec.prompt_template,
                    "verification_mode": spec.verification_mode.value,
                    "status": step_state,
                    "verification_status": v_status,
                    "completed_at_utc": completed_at,
                }
            )

        current_explanation = self._history[-1] if self._history else None
        audit_insights = [
            {
                "event_id": item.event_id,
                "timestamp_utc": item.timestamp_utc,
                "action": item.action,
                "actor_role": item.actor_role,
                "outcome": item.outcome,
                "explanation": _explain_audit_action(item.action),
            }
            for item in audits
        ]

        return {
            "isolated": True,
            "data_boundary": "ephemeral_temp_sqlcipher_sandbox",
            "paused_by_user": self._demo_paused_by_ui,
            "fsm_state": status_view.fsm_state.value,
            "arrival_status": (
                status_view.session.arrival_status.value if status_view.session else None
            ),
            "identity_verified": status_view.identity_verified,
            "session_id": status_view.session.id if status_view.session else None,
            "current_step_id": status_view.current_step.id if status_view.current_step else None,
            "current_step_title": (
                status_view.current_step.title if status_view.current_step else None
            ),
            "routine_steps": steps_payload,
            "help_active": safety_view.help_active,
            "emergency_active": safety_view.emergency.active,
            "alarm_silenced": safety_view.emergency.alarm_silenced,
            "emergency_alert_id": safety_view.emergency.alert_id,
            "door_adapter": {
                "adapter_id": door_health.adapter_id,
                "health_state": door_health.health_state.value,
                "connected": door_health.connected,
                "door_state": door_state.value,
                "error_code": door_health.last_error_code,
            },
            "current_stage": current_explanation,
            "stage_history": list(self._history[-25:]),
            "fsm_transitions": list(self._fsm_transitions[-25:]),
            "audit_insights": audit_insights,
            "hardware_lab": {
                "simulated_only": True,
                "notice": (
                    "SIMULATED HARDWARE LAB — Software-only Aiphone JQ-1ME and SwitchBot "
                    "simulations. Zero physical device or vendor API communication."
                ),
                "aiphone": {
                    "device_label": "SIMULATED · Aiphone JQ-1ME Intercom",
                    "state": self._aiphone.state.value,
                    "intercom_isolated": True,
                    "last_event_utc": self._aiphone.last_event_utc,
                },
                "switchbot": {
                    "device_label": "SIMULATED · SwitchBot Lock & Door Sensor",
                    "adapter_id": door_health.adapter_id,
                    "lock_state": "LOCKED" if self._switchbot_locked else "UNLOCKED",
                    "door_state": door_state.value,
                    "connected": door_health.connected,
                    "health_state": door_health.health_state.value,
                    "last_error_code": door_health.last_error_code,
                    "uses_door_adapter_port": True,
                },
                "events": list(reversed(self._hw_events[-25:])),
            },
            "recommended_next_action": _recommend_next_demo_action(
                fsm_state=status_view.fsm_state,
                arrival_status=(
                    status_view.session.arrival_status if status_view.session else None
                ),
                door_connected=door_health.connected,
                emergency_active=safety_view.emergency.active,
                alarm_silenced=safety_view.emergency.alarm_silenced,
                help_active=safety_view.help_active,
                current_step_title=(
                    status_view.current_step.title if status_view.current_step else None
                ),
            ),
        }


def _recommend_next_demo_action(
    *,
    fsm_state: FsmState,
    arrival_status: ArrivalStatus | None,
    door_connected: bool,
    emergency_active: bool,
    alarm_silenced: bool,
    help_active: bool,
    current_step_title: str | None,
) -> dict[str, str]:
    if not door_connected:
        return {"action": "heartbeat_adapter", "label": "Send Door Heartbeat"}
    if emergency_active and not alarm_silenced:
        return {"action": "acknowledge_emergency", "label": "Acknowledge Alarm (Silence Only)"}
    if emergency_active:
        return {"action": "clear_emergency", "label": "Clear Emergency as Parent"}
    if help_active or fsm_state == FsmState.HELP_INTERRUPT:
        return {"action": "resolve_help", "label": "Resolve Help & Resume Routine"}
    if fsm_state == FsmState.IDLE:
        return {"action": "door_open", "label": "Simulate Front Door Opening"}
    if fsm_state == FsmState.ARRIVAL_CONFIRMATION:
        return {"action": "child_checkin", "label": "Simulate Child Check-In (Unverified)"}
    if arrival_status != ArrivalStatus.PARENT_CONFIRMED:
        return {"action": "parent_verify", "label": "Confirm Arrival as Parent"}
    if current_step_title is not None:
        return {
            "action": "voice_complete_task",
            "label": f"Complete '{current_step_title}' by Voice",
        }
    return {"action": "restart_demo", "label": "Restart Workflow Demo"}


def _explain_audit_action(action: str) -> str:
    explanations = {
        "DOOR_OPEN_DETECTED": "Door sensor recorded opening (never establishes identity).",
        "CHILD_SELF_CONFIRMED": "Child checked in; remains unverified until parent check.",
        "CONFIRM_ARRIVAL": "Authenticated parent/caregiver authoritatively verified arrival.",
        "STEP_CHILD_REPORTED": "Child reported step completion (CHILD_REPORTED provenance).",
        "STEP_PARENT_VERIFIED": "Parent verified step completion (PARENT_VERIFIED).",
        "STEP_DURATION_ELAPSED": "Reminder window elapsed without proof (DURATION_ELAPSED).",
        "HELP_INTERRUPT": "Child Help paused active reminder schedule cleanly.",
        "HELP_RESOLVED": "Help guidance completed and routine resumed at the paused step.",
        "EMERGENCY_TRIGGER": "Physical long-press activated fail-safe EMERGENCY_ACTIVE.",
        "CLEAR_EMERGENCY": "Authenticated ADMIN_PARENT cleared EMERGENCY_ACTIVE.",
    }
    return explanations.get(action, f"Append-only system/parent event '{action}'.")
