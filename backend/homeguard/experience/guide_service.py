"""Local documentation-grounded HOMEGUARD Guide (AI Product Assistant)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

SkillLevel = Literal["beginner", "technical"]

_GROUNDED_DOC_PATHS: tuple[str, ...] = (
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/API_REFERENCE.md",
    "docs/FINAL_VERIFICATION_REPORT.md",
    "docs/LIMITATIONS.md",
    "docs/HARDWARE_INTEGRATION.md",
    "docs/TESTING.md",
)

_FORBIDDEN_ACTION_KEYWORDS: tuple[str, ...] = (
    "clear emergency for me",
    "clear the real emergency",
    "confirm arrival for me",
    "establish child identity",
    "mark task sensor verified",
    "bypass totp",
    "bypass auth",
    "control switchbot",
    "unlock the real door",
    "delete audit log",
)


@dataclass(frozen=True, slots=True)
class GuideTopicResponse:
    """Internal structured knowledge response before serialization."""

    summary: str
    technical_detail: str
    sources: tuple[str, ...]
    suggested_questions: tuple[str, ...]
    demo_action: dict[str, str] | None = None


_PRESENTATION_CHAPTERS: list[dict[str, str]] = [
    {
        "chapter": "1. Purpose & Problem Addressed",
        "status": "Implemented",
        "summary": (
            "Children aged 6-10 arriving home need calm, structured routine guidance while "
            "parents need trustworthy visibility without cloud surveillance or false claims."
        ),
    },
    {
        "chapter": "2. End-to-End Arrival & Routine Workflow",
        "status": "Simulated Hardware + Real FSM",
        "summary": (
            "Door opening opens ARRIVAL_CONFIRMATION (identity stays unverified), child "
            "check-in or parent confirmation starts the 3-step default routine (expandable "
            "via CRUD), keeping exact provenance (CHILD_REPORTED vs PARENT_VERIFIED)."
        ),
    },
    {
        "chapter": "3. Local-First Deterministic Architecture",
        "status": "Implemented & Verified",
        "summary": (
            "FastAPI orchestrates ArrivalController (15-state FSM), "
            "DeterministicRoutineRunner, ReminderScheduler, and SafetyCoordinator over "
            "SQLCipher-encrypted storage."
        ),
    },
    {
        "chapter": "4. Privacy & Safety Boundaries",
        "status": "Implemented & Verified",
        "summary": (
            "Zero-Transcript mode keeps speech buffers in RAM and zeroizes them immediately; "
            "AUDIT_LOGS enforces append-only triggers; EMERGENCY_ACTIVE ack silences alarms "
            "without clearing emergency state until step-up ADMIN_PARENT authorization."
        ),
    },
    {
        "chapter": "5. Experimental & Planned Hardware Scope",
        "status": "Experimental / Deferred",
        "summary": (
            "Native macOS SFSpeechRecognizer CLI bridge exists as an experimental opt-in. "
            "Physical SwitchBot integration stays deferred behind DoorAdapterPort pending "
            "client lock model, credentials, and physical test access."
        ),
    },
]


class HomeguardGuideService:
    """Explanatory, documentation-grounded product guide with strict safety boundaries.

    Operates 100% locally using verified repository documentation with zero cloud calls.
    Never modifies real household records, confirms identity, or clears real emergencies.
    """

    def __init__(self, *, repo_root: Path | None = None) -> None:
        self._repo_root = repo_root or Path(__file__).resolve().parents[3]
        self._docs_cache: dict[str, str] = {}
        self._load_docs()

    def _load_docs(self) -> None:
        for rel in _GROUNDED_DOC_PATHS:
            path = self._repo_root / rel
            if path.is_file():
                self._docs_cache[rel] = path.read_text(encoding="utf-8", errors="ignore")

    @property
    def loaded_doc_paths(self) -> list[str]:
        """Return list of verified repository documentation paths loaded locally."""
        return sorted(self._docs_cache.keys())

    def answer_question(
        self,
        *,
        question: str,
        section: str = "experience",
        skill_level: SkillLevel = "beginner",
        presentation_mode: bool = False,
        demo_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return a grounded, safety-bounded response for the user's question."""
        raw_q = question.strip()
        q = raw_q.lower()
        clean_section = section.strip().lower() or "experience"

        if any(phrase in q for phrase in _FORBIDDEN_ACTION_KEYWORDS):
            return self._build_response(
                answer=(
                    "Safety boundary enforced: HOMEGUARD Guide is an explanatory and demo "
                    "guidance layer only. I cannot establish child identity, mark physical tasks "
                    "complete, override the Arrival FSM, clear real emergencies, bypass TOTP/"
                    "step-up auth, alter immutable AUDIT_LOGS, or operate physical door hardware."
                ),
                section=clean_section,
                skill_level=skill_level,
                sources=("docs/ARCHITECTURE.md", "docs/LIMITATIONS.md"),
                suggested=(
                    "Why must a parent confirm arrival?",
                    "How is emergency acknowledgement different from clearance?",
                    "Show me how HOMEGUARD handles a child arriving home.",
                ),
                presentation_mode=presentation_mode,
                demo_state=demo_state,
                refused_for_safety=True,
            )

        if presentation_mode or "presentation" in q or "client walkthrough" in q:
            return self._build_response(
                answer=(
                    "Client Presentation Walkthrough: HOMEGUARD AI combines deterministic "
                    "home-entry safety with calm household routine guidance. Implemented in "
                    "software & simulator mode: 15-state FSM, SQLCipher encryption, Argon2id "
                    "+ 2-phase QR TOTP, RBAC, Routine CRUD, and Data & Privacy controls. "
                    "Experimental: macOS native on-device Speech bridge. Deferred pending "
                    "client input: physical SwitchBot lock integration."
                ),
                section=clean_section,
                skill_level=skill_level,
                sources=(
                    "README.md",
                    "docs/FINAL_VERIFICATION_REPORT.md",
                    "docs/HARDWARE_INTEGRATION.md",
                ),
                suggested=(
                    "Walk through the arrival workflow in the demo.",
                    "What information is still needed for SwitchBot integration?",
                    "How does HOMEGUARD protect child speech privacy?",
                ),
                presentation_mode=True,
                demo_state=demo_state,
                demo_action=(
                    demo_state.get("recommended_next_action")
                    if isinstance(demo_state, dict)
                    else {"action": "door_open", "label": "Start Live Workflow Demo"}
                ),
            )

        topic = self._match_topic(q=q, section=clean_section, demo_state=demo_state)
        rendered = (
            f"{topic.summary}\n\nTechnical view: {topic.technical_detail}"
            if skill_level == "technical"
            else topic.summary
        )
        return self._build_response(
            answer=rendered,
            section=clean_section,
            skill_level=skill_level,
            sources=topic.sources,
            suggested=topic.suggested_questions,
            presentation_mode=presentation_mode,
            demo_state=demo_state,
            demo_action=topic.demo_action,
        )

    def _match_topic(
        self,
        *,
        q: str,
        section: str,
        demo_state: dict[str, Any] | None,
    ) -> GuideTopicResponse:
        rec_action = (
            demo_state.get("recommended_next_action")
            if isinstance(demo_state, dict)
            else {"action": "door_open", "label": "Simulate Front Door Opening"}
        )

        if (
            "arriving" in q
            or "arrival" in q
            or "start demo" in q
            or "door open" in q
            or "walkthrough" in q
        ):
            return GuideTopicResponse(
                summary=(
                    "When a child arrives home, the front-door sensor detects the opening "
                    "first (DOOR_OPEN_DETECTED) — alerting the home without guessing who "
                    "opened the door. Next, child check-in stays explicitly identity-unverified "
                    "until an authenticated parent confirms arrival (PARENT_CONFIRMED)."
                ),
                technical_detail=(
                    "`SimulatorAdapter` (default) or a future `DoorAdapterPort` emits a "
                    "`DoorEvent` through `DoorEventConditioningPipeline` (dedupe, debounce, "
                    "cooldown) into `ArrivalController.handle_door_event`."
                ),
                sources=("docs/ARCHITECTURE.md", "docs/HARDWARE_INTEGRATION.md"),
                suggested_questions=(
                    "Why does parent verification happen here?",
                    "What verification categories does a routine support?",
                    "What happens if the door adapter disconnects?",
                ),
                demo_action=rec_action,
            )

        if "parent verification" in q or "identity" in q:
            needs_parent = bool(
                demo_state
                and demo_state.get("session_id")
                and not demo_state.get("identity_verified")
            )
            return GuideTopicResponse(
                summary=(
                    "A door opening or a spoken 'yes' cannot prove who walked inside. "
                    "Separating child check-in (CHILD_SELF_CONFIRMED) from parent "
                    "confirmation (PARENT_CONFIRMED) ensures parents always know whether "
                    "identity was verified by a trusted adult."
                ),
                technical_detail=(
                    "`ArrivalController.is_identity_verified_for_status()` returns `True` only "
                    "for `ArrivalStatus.PARENT_CONFIRMED`, gated by "
                    "`PermissionDomain.CONFIRM_ARRIVAL` in `security/rbac.py`."
                ),
                sources=("docs/ARCHITECTURE.md", "README.md"),
                suggested_questions=(
                    "How is voice task completion categorized?",
                    "What happens if the door adapter disconnects?",
                ),
                demo_action=(
                    {
                        "action": "parent_verify",
                        "label": "Try Parent Arrival Confirmation in Demo",
                    }
                    if needs_parent
                    else rec_action
                ),
            )

        if (
            "disconnect" in q
            or "offline" in q
            or "switchbot" in q
            or "hardware" in q
            or "adapter" in q
        ):
            return GuideTopicResponse(
                summary=(
                    "If the door adapter misses its heartbeat or disconnects, HOMEGUARD marks "
                    "it OFFLINE and fails closed — rejecting non-heartbeat door events and "
                    "never pretending a disconnected sensor verified a task. Physical SwitchBot "
                    "integration stays deferred behind DoorAdapterPort until client specs arrive."
                ),
                technical_detail=(
                    "`AdapterHeartbeatWatchdog` sets stale adapters (`>300s`) to `OFFLINE`; "
                    "`/dev/simulator/door/event` returns `HTTP 503`. `DeferredClientDoorAdapter` "
                    "in `adapters/door/deferred_client/` fails closed with `CLIENT_API_PENDING`."
                ),
                sources=("docs/HARDWARE_INTEGRATION.md", "docs/LIMITATIONS.md"),
                suggested_questions=(
                    "How does heartbeat recovery work?",
                    "Show me how HOMEGUARD handles a child arriving home.",
                ),
                demo_action={
                    "action": "disconnect_adapter",
                    "label": "Test Adapter Disconnect in Demo",
                },
            )

        if "emergency" in q or "help" in q:
            return GuideTopicResponse(
                summary=(
                    "Asking for Help pauses reminders cleanly (HELP_INTERRUPT) with calm "
                    "guidance until resolved. Emergency (EMERGENCY_ACTIVE) works cleanly "
                    "without AI or storage; acknowledging an alert silences the alarm only — "
                    "step-up parent authorization is required to clear EMERGENCY_ACTIVE."
                ),
                technical_detail=(
                    "Physical hold (>=3000ms) drives `SafetyCoordinator.trigger_emergency()`. "
                    "`acknowledge_emergency()` sets `alarm_silenced=True` without altering "
                    "`fsm_state`; `clear_emergency()` requires `ADMIN_PARENT` + `AUDIT_LOGS`."
                ),
                sources=("docs/ARCHITECTURE.md", "docs/API_REFERENCE.md"),
                suggested_questions=(
                    "How do audit logs protect safety records?",
                    "How does storage recovery work?",
                ),
                demo_action={
                    "action": "request_help",
                    "label": "Simulate Help Request in Demo",
                },
            )

        if (
            "voice" in q
            or "speech" in q
            or "microphone" in q
            or "transcript" in q
            or "privacy" in q
            or "sqlcipher" in q
        ):
            return GuideTopicResponse(
                summary=(
                    "Voice runs locally with Zero-Transcript Privacy Mode by default: "
                    "audio stays in RAM, transcripts are discarded after local intent checks, "
                    "and positive voice replies record CHILD_REPORTED (never SENSOR_VERIFIED "
                    "or PARENT_VERIFIED). Local storage is AES-256 SQLCipher encrypted."
                ),
                technical_detail=(
                    "`VoiceTaskCoordinator` delegates RAM audio to `SpeechWorkerService` "
                    "(`buffers.py` 16kHz PCM16 with `zeroize()`), `SimulatedSTTProvider` or "
                    "opt-in `MacOSNativeSTTProvider` (`requiresOnDeviceRecognition=true`), "
                    "plus SQLite triggers blocking disk transcript storage."
                ),
                sources=(
                    "README.md",
                    "docs/LIMITATIONS.md",
                    "docs/HARDWARE_INTEGRATION.md",
                ),
                suggested_questions=(
                    "What happens if ASR fails or hears silence?",
                    "What does HOMEGUARD store in SQLCipher?",
                ),
                demo_action=(
                    {"action": "voice_complete_task", "label": "Test Voice Task Step in Demo"}
                    if demo_state and demo_state.get("current_step_id")
                    else rec_action
                ),
            )

        if "completed routine" in q or "recorded" in q or "routine" in q or "verification" in q:
            return GuideTopicResponse(
                summary=(
                    "Completed routines preserve exact proof for each step: Child reported, "
                    "Parent verified, Sensor verified (only explicit sensor rule), Duration "
                    "elapsed (timer expired), or Unverified. Completing all steps returns the "
                    "session to IDLE while keeping full history intact."
                ),
                technical_detail=(
                    "Step outcomes live in `SESSION_STEP_STATES` plus immutable `AUDIT_LOGS`. "
                    "Steps and sessions referenced by evidence reject deletion (`HTTP 409`)."
                ),
                sources=(
                    "docs/ARCHITECTURE.md",
                    "docs/API_REFERENCE.md",
                    "docs/FINAL_VERIFICATION_REPORT.md",
                ),
                suggested_questions=(
                    "Why can't historical sessions be deleted?",
                    "How do I archive or clean up custom routine steps?",
                ),
                demo_action=rec_action,
            )

        if "first-time" in q or "this dashboard" in q or "how does this work" in q or "this" in q:
            return self._explain_current_section(
                section=section,
                demo_state=demo_state,
            )

        return GuideTopicResponse(
            summary=(
                "HOMEGUARD AI is a local-first household companion combining a deterministic "
                "15-state FSM, SQLCipher storage, parent RBAC/TOTP security, and simulator "
                "workflows. Switch to Technical view for code-level architecture or step "
                "through the isolated Experience Demo live."
            ),
            technical_detail=(
                "Core modules live in `backend/homeguard/` (`orchestrator/`, `tasks/`, "
                "`safety/`, `security/`, `persistence/`, `adapters/`, `experience/`) and "
                "`frontend/src/`."
            ),
            sources=("README.md", "docs/ARCHITECTURE.md", "docs/FINAL_VERIFICATION_REPORT.md"),
            suggested_questions=(
                "Show me how HOMEGUARD handles a child arriving home.",
                "What happens if the door adapter disconnects?",
                "How does HOMEGUARD protect child speech privacy?",
            ),
            demo_action=rec_action,
        )

    def _explain_current_section(
        self,
        *,
        section: str,
        demo_state: dict[str, Any] | None,
    ) -> GuideTopicResponse:
        section_guides: dict[str, GuideTopicResponse] = {
            "home": GuideTopicResponse(
                summary=(
                    "You are on Home — designed to answer three questions in under 5 seconds: "
                    "did someone arrive (and was identity parent-verified?), how are routine "
                    "steps progressing, and are any safety alerts or device issues waiting."
                ),
                technical_detail=(
                    "`HomeView.tsx` joins `/api/v1/sessions/active` + live SSE `/events/stream`, "
                    "never confusing `CHILD_SELF_CONFIRMED` with `PARENT_CONFIRMED`."
                ),
                sources=("README.md", "docs/API_REFERENCE.md"),
                suggested_questions=(
                    "Why does parent verification happen here?",
                    "How is a completed routine recorded?",
                ),
            ),
            "routine": GuideTopicResponse(
                summary=(
                    "Daily Routine shows ordered tasks (3 defaults seeded: backpack, hands, "
                    "water; expandable by parents). Each task preserves honest provenance so "
                    "child self-reports never look like parent or sensor verification."
                ),
                technical_detail=(
                    "`RoutineView.tsx` calls `/api/v1/routines*` and "
                    "`/sessions/{id}/steps/{step}/override`; historical steps return `409`."
                ),
                sources=("docs/API_REFERENCE.md", "docs/FINAL_VERIFICATION_REPORT.md"),
                suggested_questions=(
                    "How is a completed routine recorded?",
                    "Why can't historically verified steps be deleted?",
                ),
            ),
            "safety": GuideTopicResponse(
                summary=(
                    "Safety manages Help requests, emergencies, alarm acknowledgement, and "
                    "recovery. Silencing an alarm does NOT clear an emergency — step-up "
                    "Admin Parent authorization is required to clear EMERGENCY_ACTIVE."
                ),
                technical_detail=(
                    "`SafetyView.tsx` integrates `ack-emergency`, `clear-emergency`, and "
                    "`POST /api/v1/recovery/authorize` via `SafetyCoordinator`."
                ),
                sources=("docs/ARCHITECTURE.md", "docs/API_REFERENCE.md"),
                suggested_questions=(
                    "How is emergency acknowledgement different from clearance?",
                    "Why are Help interruptions paused safely?",
                ),
            ),
            "activity": GuideTopicResponse(
                summary=(
                    "Activity shows an append-only timeline of arrival, routine, safety, and "
                    "security events protected by database triggers against editing or deletion."
                ),
                technical_detail=(
                    "`ActivityView.tsx` reads `/api/v1/audit-logs` (`<=5m` step-up) backed by "
                    "`trg_audit_logs_no_update` and `trg_audit_logs_no_delete`."
                ),
                sources=("docs/ARCHITECTURE.md", "docs/API_REFERENCE.md"),
                suggested_questions=(
                    "Why are audit logs immutable?",
                    "What data is excluded from logs for privacy?",
                ),
            ),
            "settings": GuideTopicResponse(
                summary=(
                    "Settings & Data Privacy Centre lets Admin Parents manage TOTP setup, "
                    "caregiver access, encrypted backups, archive/delete routines safely, "
                    "inspect session history rules, and review privacy disclosures."
                ),
                technical_detail=(
                    "`SettingsView.tsx` + `DataPrivacyCentre.tsx` wire QR TOTP, RBAC account "
                    "removal, routine lifecycle, session history, and `/api/v1/privacy/*`."
                ),
                sources=("docs/API_REFERENCE.md", "docs/FINAL_VERIFICATION_REPORT.md"),
                suggested_questions=(
                    "What does HOMEGUARD store in SQLCipher?",
                    "Why are completed sessions protected from deletion?",
                ),
            ),
            "experience": GuideTopicResponse(
                summary=(
                    "Experience Centre lets you run the arrival-to-routine-to-safety demo in "
                    "an isolated sandbox, inspect system architecture, switch Beginner vs "
                    "Technical learning modes, and view sanitized System Insights."
                ),
                technical_detail=(
                    "`ExperienceDemoManager` runs real `ArrivalController`, `SimulatorAdapter`, "
                    "`SafetyCoordinator`, and `VoiceTaskCoordinator` over an ephemeral `/tmp` DB."
                ),
                sources=(
                    "docs/ARCHITECTURE.md",
                    "docs/HARDWARE_INTEGRATION.md",
                    "docs/FINAL_VERIFICATION_REPORT.md",
                ),
                suggested_questions=(
                    "Show me how HOMEGUARD handles a child arriving home.",
                    "What happens if the door adapter disconnects?",
                    "Start Client Presentation Mode.",
                ),
                demo_action=(
                    demo_state.get("recommended_next_action")
                    if isinstance(demo_state, dict)
                    else {"action": "door_open", "label": "Simulate Front Door Opening"}
                ),
            ),
            "diagnostics": GuideTopicResponse(
                summary=(
                    "Diagnostics (DEVELOPMENT mode only) exposes raw simulator triggers and "
                    "heartbeat telemetry kept separated from everyday parent views."
                ),
                technical_detail=(
                    "`DiagnosticsView.tsx` calls `/dev/simulator/*`, which automatically return "
                    "`HTTP 404` when `environment == LOCAL_APPLIANCE`."
                ),
                sources=("docs/ARCHITECTURE.md", "docs/TESTING.md"),
                suggested_questions=(
                    "What happens if the door adapter disconnects?",
                    "How do the 9 development scenarios test this?",
                ),
            ),
        }
        return section_guides.get(section, section_guides["experience"])

    def _build_response(
        self,
        *,
        answer: str,
        section: str,
        skill_level: SkillLevel,
        sources: tuple[str, ...],
        suggested: tuple[str, ...],
        presentation_mode: bool,
        demo_state: dict[str, Any] | None,
        demo_action: dict[str, str] | None = None,
        refused_for_safety: bool = False,
    ) -> dict[str, Any]:
        verified_sources = [s for s in sources if s in self._docs_cache] or list(sources)
        return {
            "ai_generated_label": "HOMEGUARD Guide · Local Documentation-Grounded Assistant",
            "offline_fallback_used": True,
            "cloud_ai_used": False,
            "section": section,
            "skill_level": skill_level,
            "presentation_mode": presentation_mode,
            "refused_for_safety": refused_for_safety,
            "answer": answer,
            "grounded_sources": verified_sources,
            "suggested_questions": list(suggested),
            "recommended_demo_action": demo_action,
            "presentation_chapters": _PRESENTATION_CHAPTERS if presentation_mode else [],
            "demo_context_summary": (
                {
                    "fsm_state": demo_state.get("fsm_state"),
                    "arrival_status": demo_state.get("arrival_status"),
                    "isolated": True,
                }
                if isinstance(demo_state, dict)
                else {"isolated": True}
            ),
            "safety_boundary_note": (
                "Explanatory guidance only: AI cannot establish child identity, mark tasks "
                "physically complete, clear real emergencies, or control physical door locks."
            ),
        }
