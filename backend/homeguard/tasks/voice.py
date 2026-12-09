"""Voice-only child routine task completion coordinator (RAM-only audio, deterministic FSM)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from speech_worker import SpeechWorkerService

from homeguard.adapters.ai import IntentType
from homeguard.adapters.speech import PlaybackStatus
from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import FsmState, MicState, VerificationStatus
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.session_repository import (
    InvalidSessionTransitionError,
    TaskStepRecord,
)

if TYPE_CHECKING:
    from homeguard.orchestrator.arrival_controller import ArrivalController
    from homeguard.safety.coordinator import SafetyCoordinator

logger = logging.getLogger(__name__)

VoiceTurnStatus = Literal[
    "child_reported_completed",
    "awaiting_non_voice_verification",
    "negative_kept_pending",
    "clarification_requested",
    "silence_retry",
    "help_requested",
    "emergency_flagged",
    "mic_unavailable",
    "asr_failed",
    "blocked_by_state",
]

_VERB_PARTICIPLE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("wash ", "washed "),
    ("put ", "put "),
    ("take ", "taken "),
    ("drink ", "drunk "),
    ("brush ", "brushed "),
    ("hang ", "hung "),
    ("unpack ", "unpacked "),
    ("clean ", "cleaned "),
    ("finish ", "finished "),
)

_BLOCKED_VOICE_FSM_STATES: frozenset[FsmState] = frozenset(
    {
        FsmState.IDLE,
        FsmState.ARRIVAL_CONFIRMATION,
        FsmState.HELP_INTERRUPT,
        FsmState.PARENT_PAUSED,
        FsmState.ESCALATED_HELP,
        FsmState.ESCALATED_UNVERIFIED,
        FsmState.STEP_CANNOT_COMPLETE,
        FsmState.SESSION_COMPLETE,
        FsmState.DEGRADED_RECOVERY_MODE,
    }
)


def build_task_question_prompt(step: TaskStepRecord) -> str:
    """Turn an authoritative routine step title into a friendly yes/no question."""
    clean = step.title.strip().rstrip(".?!")
    if not clean:
        return "Have you finished your current task?"
    lower = clean[0].lower() + clean[1:]
    for prefix, participle in _VERB_PARTICIPLE_PREFIXES:
        if lower.startswith(prefix):
            return f"Have you {participle}{lower[len(prefix) :]}?"
    return f"Have you finished {lower}?"


@dataclass(frozen=True, slots=True)
class VoiceTurnOutcome:
    """Outcome of processing a single child voice task turn deterministically."""

    status: VoiceTurnStatus
    session_id: str | None
    fsm_state: FsmState
    step_id: str | None
    step_title: str | None
    verification_status: VerificationStatus | None
    spoken_response: str
    playback_degraded: bool
    mic_state: MicState
    buffer_zeroized: bool
    intent: IntentType | None
    retry_count: int = 0
    next_step_id: str | None = None
    next_step_title: str | None = None
    next_question_prompt: str | None = None
    session_completed: bool = False


class VoiceTaskCoordinator:
    """Coordinates voice prompts, RAM-only ASR/intent classification, and FSM task updates."""

    def __init__(
        self,
        *,
        arrival_controller: ArrivalController,
        speech_worker: SpeechWorkerService,
        safety_coordinator: SafetyCoordinator | None = None,
        max_silence_retries: int = 2,
    ) -> None:
        self._arrival = arrival_controller
        self._speech_worker = speech_worker
        self._safety = safety_coordinator
        self._max_silence_retries = max(1, max_silence_retries)
        self._silence_retries: dict[tuple[str, str], int] = {}

    async def prompt_current_task(
        self,
        *,
        session_id: str | None = None,
    ) -> tuple[TaskStepRecord | None, str, PlaybackStatus, FsmState]:
        """Verbally ask the child about the active pending step from authoritative DB state."""
        status_view = await self._arrival.get_status(session_id=session_id)
        if status_view.fsm_state == FsmState.EMERGENCY_ACTIVE:
            text = "Emergency alert is active. Please wait for a parent."
            playback = self._speech_worker.speak_or_fallback(
                text=text, clip_id="emergency_active_v1"
            )
            return None, text, playback, status_view.fsm_state

        if (
            status_view.degraded_mode
            or status_view.session is None
            or status_view.fsm_state in _BLOCKED_VOICE_FSM_STATES
            or status_view.current_step is None
        ):
            text = "No routine task is waiting right now."
            playback = self._speech_worker.speak_or_fallback(text=text)
            return None, text, playback, status_view.fsm_state

        step = status_view.current_step
        question = build_task_question_prompt(step)
        playback = self._speech_worker.speak_or_fallback(text=question, clip_id=step.id)
        return step, question, playback, status_view.fsm_state

    async def process_voice_turn(
        self,
        frame_bytes: bytes,
        *,
        session_id: str | None = None,
    ) -> VoiceTurnOutcome:
        """Process one child voice response deterministically without logging raw audio/text."""
        status_view = await self._arrival.get_status(session_id=session_id)
        mic_snap = self._speech_worker.mic_snapshot()

        if status_view.fsm_state == FsmState.EMERGENCY_ACTIVE:
            self._speech_worker.turn_buffer.zeroize()
            reply = "Emergency alert is active. Please wait for a parent."
            playback = self._speech_worker.speak_or_fallback(
                text=reply, clip_id="emergency_active_v1"
            )
            return VoiceTurnOutcome(
                status="emergency_flagged",
                session_id=status_view.session.id if status_view.session else None,
                fsm_state=FsmState.EMERGENCY_ACTIVE,
                step_id=None,
                step_title=None,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=mic_snap.mic_state,
                buffer_zeroized=self._speech_worker.turn_buffer.is_zeroized,
                intent=None,
            )

        if status_view.degraded_mode or status_view.fsm_state == FsmState.DEGRADED_RECOVERY_MODE:
            self._speech_worker.turn_buffer.zeroize()
            reply = "Storage recovery is needed before tasks can be saved."
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="blocked_by_state",
                session_id=status_view.session.id if status_view.session else None,
                fsm_state=status_view.fsm_state,
                step_id=None,
                step_title=None,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=mic_snap.mic_state,
                buffer_zeroized=self._speech_worker.turn_buffer.is_zeroized,
                intent=None,
            )

        if (
            status_view.session is None
            or status_view.fsm_state in _BLOCKED_VOICE_FSM_STATES
            or status_view.current_step is None
        ):
            self._speech_worker.turn_buffer.zeroize()
            if status_view.fsm_state == FsmState.ARRIVAL_CONFIRMATION:
                reply = "Please confirm your arrival first before starting your tasks."
            elif status_view.fsm_state in (FsmState.HELP_INTERRUPT, FsmState.PARENT_PAUSED):
                reply = "Your routine is paused right now."
            else:
                reply = "There is no active routine task right now."
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="blocked_by_state",
                session_id=status_view.session.id if status_view.session else None,
                fsm_state=status_view.fsm_state,
                step_id=None,
                step_title=None,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=mic_snap.mic_state,
                buffer_zeroized=self._speech_worker.turn_buffer.is_zeroized,
                intent=None,
            )

        active_session = status_view.session
        current_step = status_view.current_step
        turn = self._speech_worker.process_ram_turn(
            frame_bytes,
            step_title=current_step.title,
            is_emergency_active=False,
            window_or_session_active=True,
        )

        if turn.mic_state == MicState.HARDWARE_MUTED:
            reply = "The microphone is muted right now."
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="mic_unavailable",
                session_id=active_session.id,
                fsm_state=status_view.fsm_state,
                step_id=current_step.id,
                step_title=current_step.title,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=None,
            )

        if turn.mic_state == MicState.AUDIO_FAULT or turn.degraded or turn.intent is None:
            reply = (
                "I had trouble hearing clearly right now. "
                f"When you're ready, please try again for: {current_step.title}."
            )
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="asr_failed",
                session_id=active_session.id,
                fsm_state=status_view.fsm_state,
                step_id=current_step.id,
                step_title=current_step.title,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=turn.intent.intent if turn.intent is not None else None,
            )

        classified = turn.intent
        retry_key = (active_session.id, current_step.id)

        if classified.intent == IntentType.EMERGENCY_PHRASE or classified.safety_flag:
            reply = (
                "If this is an emergency, press the emergency button "
                "or find a grown-up right away."
            )
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="emergency_flagged",
                session_id=active_session.id,
                fsm_state=status_view.fsm_state,
                step_id=current_step.id,
                step_title=current_step.title,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=classified.intent,
            )

        if classified.intent == IntentType.HELP_REQUEST:
            next_fsm: FsmState = status_view.fsm_state
            if self._safety is not None:
                help_res = await self._safety.request_help(reason="child_voice_help_request")
                next_fsm = help_res.fsm_state
            reply = "Okay, I paused your routine and let a parent know you need help."
            playback = self._speech_worker.speak_or_fallback(text=reply, clip_id="help_paused_v1")
            return VoiceTurnOutcome(
                status="help_requested",
                session_id=active_session.id,
                fsm_state=next_fsm,
                step_id=current_step.id,
                step_title=current_step.title,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=classified.intent,
            )

        if classified.intent in (IntentType.TASK_NOT_DONE, IntentType.CANNOT_COMPLETE):
            self._silence_retries.pop(retry_key, None)
            lower_title = current_step.title[0].lower() + current_step.title[1:]
            if classified.intent == IntentType.CANNOT_COMPLETE:
                reply = (
                    f"That's okay. Let me know when you can {lower_title}, "
                    "or say help if you need a parent."
                )
            else:
                reply = (
                    f"No problem! Take your time to {lower_title}, "
                    "and tell me when you're done."
                )
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="negative_kept_pending",
                session_id=active_session.id,
                fsm_state=status_view.fsm_state,
                step_id=current_step.id,
                step_title=current_step.title,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=classified.intent,
            )

        if classified.intent == IntentType.COMPLETE_STEP and classified.claimed_step_completed:
            if current_step.verification_mode != VerificationStatus.CHILD_REPORTED:
                lower_title = current_step.title[0].lower() + current_step.title[1:]
                if current_step.verification_mode == VerificationStatus.SENSOR_VERIFIED:
                    reply = (
                        "Thanks for letting me know! I'll wait for the "
                        f"sensor check on {lower_title}."
                    )
                else:
                    reply = (
                        "Thanks for letting me know! A parent will "
                        f"confirm {lower_title} shortly."
                    )
                playback = self._speech_worker.speak_or_fallback(text=reply)
                return VoiceTurnOutcome(
                    status="awaiting_non_voice_verification",
                    session_id=active_session.id,
                    fsm_state=status_view.fsm_state,
                    step_id=current_step.id,
                    step_title=current_step.title,
                    verification_status=None,
                    spoken_response=reply,
                    playback_degraded=playback.degraded,
                    mic_state=turn.mic_state,
                    buffer_zeroized=turn.buffer_zeroized,
                    intent=classified.intent,
                )

            try:
                persist_res = await self._arrival.report_task_completed(
                    session_id=active_session.id,
                    mark_unverified=False,
                    reason="child_reported_via_voice",
                    emit_next_prompt=False,
                )
            except (InvalidSessionTransitionError, PersistenceError) as exc:
                err_code = exc.error_code if isinstance(exc, PersistenceError) else "INVALID_STATE"
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "step_evaluated",
                    fields={
                        "session_id": active_session.id,
                        "step_id": current_step.id,
                        "outcome": "failed",
                        "error_code": err_code or "STEP_PERSIST_FAILED",
                    },
                )
                reply = "I couldn't save that right now. Please try again in a moment."
                playback = self._speech_worker.speak_or_fallback(text=reply)
                return VoiceTurnOutcome(
                    status="blocked_by_state",
                    session_id=active_session.id,
                    fsm_state=status_view.fsm_state,
                    step_id=current_step.id,
                    step_title=current_step.title,
                    verification_status=None,
                    spoken_response=reply,
                    playback_degraded=playback.degraded,
                    mic_state=turn.mic_state,
                    buffer_zeroized=turn.buffer_zeroized,
                    intent=classified.intent,
                )

            self._silence_retries.pop(retry_key, None)
            if persist_res.session_completed:
                reply = "Okay! Awesome job, you've finished all of your routine tasks."
                playback = self._speech_worker.speak_or_fallback(
                    text=reply, clip_id="routine_complete_v1"
                )
                return VoiceTurnOutcome(
                    status="child_reported_completed",
                    session_id=persist_res.session.id,
                    fsm_state=persist_res.session.fsm_state,
                    step_id=persist_res.step_state.step_id,
                    step_title=current_step.title,
                    verification_status=persist_res.step_state.verification_status,
                    spoken_response=reply,
                    playback_degraded=playback.degraded,
                    mic_state=turn.mic_state,
                    buffer_zeroized=turn.buffer_zeroized,
                    intent=classified.intent,
                    session_completed=True,
                )

            assert persist_res.next_step is not None
            next_q = build_task_question_prompt(persist_res.next_step)
            reply = f"Okay! Let's move to the next task. {next_q}"
            playback = self._speech_worker.speak_or_fallback(
                text=reply, clip_id=persist_res.next_step.id
            )
            return VoiceTurnOutcome(
                status="child_reported_completed",
                session_id=persist_res.session.id,
                fsm_state=persist_res.session.fsm_state,
                step_id=persist_res.step_state.step_id,
                step_title=current_step.title,
                verification_status=persist_res.step_state.verification_status,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=classified.intent,
                next_step_id=persist_res.next_step.id,
                next_step_title=persist_res.next_step.title,
                next_question_prompt=next_q,
                session_completed=False,
            )

        # Ambiguous, silence, or unrelated response -> ask to repeat cleanly
        question = build_task_question_prompt(current_step)
        if classified.reason == "empty_input":
            retries = self._silence_retries.get(retry_key, 0) + 1
            self._silence_retries[retry_key] = retries
            if retries > self._max_silence_retries:
                reply = (
                    f"No rush — {question} Just say yes when you're ready, "
                    "or say help if you need a grown-up."
                )
            else:
                reply = f"I didn't hear you. {question} Please say yes or no."
            playback = self._speech_worker.speak_or_fallback(text=reply)
            return VoiceTurnOutcome(
                status="silence_retry",
                session_id=active_session.id,
                fsm_state=status_view.fsm_state,
                step_id=current_step.id,
                step_title=current_step.title,
                verification_status=None,
                spoken_response=reply,
                playback_degraded=playback.degraded,
                mic_state=turn.mic_state,
                buffer_zeroized=turn.buffer_zeroized,
                intent=classified.intent,
                retry_count=retries,
            )

        reply = f"I didn't quite catch that. {question} Could you please repeat yes or no?"
        playback = self._speech_worker.speak_or_fallback(text=reply)
        return VoiceTurnOutcome(
            status="clarification_requested",
            session_id=active_session.id,
            fsm_state=status_view.fsm_state,
            step_id=current_step.id,
            step_title=current_step.title,
            verification_status=None,
            spoken_response=reply,
            playback_degraded=playback.degraded,
            mic_state=turn.mic_state,
            buffer_zeroized=turn.buffer_zeroized,
            intent=classified.intent,
        )
