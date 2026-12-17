"""FastAPI composition root and lifespan management for HOMEGUARD AI (Phase 2)."""

from __future__ import annotations

import asyncio
import logging
import ssl
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from speech_worker import SpeechWorkerService

from homeguard import __version__
from homeguard.adapters.ai import DeterministicIntentClassifier
from homeguard.adapters.button import ButtonSimulator
from homeguard.adapters.door import (
    DeferredAdapterConfig,
    DeferredClientDoorAdapter,
    DoorAdapterPort,
    SimulatorAdapter,
)
from homeguard.adapters.home_assistant import HomeAssistantAdapter
from homeguard.adapters.speech import (
    LocalAudioPlaybackAdapter,
    MacOSNativeSTTProvider,
    PreCachedAudioBank,
    SimulatedAudioDeviceDriver,
    SimulatedSTTProvider,
    SimulatedTTSProvider,
    STTProvider,
)
from homeguard.api.auth import router as auth_router
from homeguard.api.dev_simulator import router as dev_simulator_router
from homeguard.api.events import EventBus
from homeguard.api.events import router as events_router
from homeguard.api.experience import router as experience_router
from homeguard.api.gmail import router as gmail_router
from homeguard.api.health import RuntimeStatus
from homeguard.api.health import router as health_router
from homeguard.api.household import router as household_router
from homeguard.api.parent import router as parent_router
from homeguard.companion import CompanionService, OllamaClient
from homeguard.config import HomeguardSettings, configure_logging, load_settings
from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import EnvironmentMode
from homeguard.experience import ExperienceDemoManager, HomeguardGuideService
from homeguard.gateway import IntegrationGateway
from homeguard.gmail import GmailOAuthClient, GmailRepository, GmailSyncService
from homeguard.orchestrator import ArrivalController, OperationalRecoveryCoordinator
from homeguard.persistence import (
    AuthRepository,
    BackupService,
    DekRotationManager,
    DevLocalKeyProvider,
    DoorEventRepository,
    KeyProvider,
    PersistenceError,
    PrimaryWriterCoordinator,
    ReminderRepository,
    SafetyRepository,
    SessionRepository,
    StorageHealthError,
    StorageMonitor,
    apply_migrations,
    check_storage_healthy,
    create_persistent_dev_key_provider,
    open_encrypted_connection,
    reconcile_pending_privacy_cleanup,
)
from homeguard.persistence.household_repository import HouseholdRepository
from homeguard.persistence.nas_storage import QnapNasStorageService
from homeguard.safety import SafetyCoordinator
from homeguard.security import AuthSessionStore, LoginRateLimiter, hash_password
from homeguard.tasks import (
    DeterministicRoutineRunner,
    ReminderScheduler,
    VoiceTaskCoordinator,
    build_demo_task_specs,
)


def create_app(
    settings: HomeguardSettings | None = None,
    *,
    key_provider: KeyProvider | None = None,
    writer_coordinator: PrimaryWriterCoordinator | None = None,
    backup_service: BackupService | None = None,
    rotation_manager: DekRotationManager | None = None,
    storage_monitor: StorageMonitor | None = None,
    session_repository: SessionRepository | None = None,
    safety_repository: SafetyRepository | None = None,
    arrival_controller: ArrivalController | None = None,
    safety_coordinator: SafetyCoordinator | None = None,
    db_usage_provider: Callable[[int], float] | None = None,
    backup_usage_provider: Callable[[int], float] | None = None,
    staging_usage_provider: Callable[[int], float] | None = None,
) -> FastAPI:
    """Construct the FastAPI app with validated settings, startup recovery, & monitor task."""
    resolved_settings = settings if settings is not None else load_settings()
    logger = configure_logging(resolved_settings.app.log_level)

    runtime_status = RuntimeStatus(
        started_at_monotonic=time.monotonic(),
        started_at_utc=datetime.now(tz=UTC),
        environment=resolved_settings.app.environment,
        bind_host=resolved_settings.app.bind_host,
        port=resolved_settings.app.port,
        ready=False,
        shutting_down=False,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime: RuntimeStatus = application.state.runtime
        runtime.shutting_down = False
        runtime.ready = False
        application.state.storage_monitor_task = None
        ephemeral_dir: tempfile.TemporaryDirectory[str] | None = None
        monitor_task: asyncio.Task[None] | None = None
        monitor_async_lock = asyncio.Lock()
        door_adapter: DoorAdapterPort | None = None
        button_adapter: ButtonSimulator | None = None
        resolved_arrival_controller: ArrivalController | None = None
        stt_provider: STTProvider | None = None

        try:
            configured_data_dir = resolved_settings.persistence.data_dir
            if configured_data_dir is None:
                if resolved_settings.app.environment == EnvironmentMode.LOCAL_APPLIANCE:
                    raise PersistenceError(
                        "persistence.data_dir is required in LOCAL_APPLIANCE mode.",
                        error_code="PERSISTENCE_CONFIG_MISSING",
                    )
                ephemeral_dir = tempfile.TemporaryDirectory(prefix="homeguard-runtime-")
                data_dir = Path(ephemeral_dir.name)
            else:
                data_dir = configured_data_dir
                data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

            db_path = data_dir / "homeguard.db"
            staging_dir = data_dir / "staging"
            backup_dir = data_dir / "backups"
            state_dir = data_dir / "state"
            for sub in (staging_dir, backup_dir, state_dir):
                existed = sub.exists()
                sub.mkdir(mode=0o700, parents=True, exist_ok=True)
                if not existed:
                    sub.chmod(0o700)

            if key_provider is not None:
                resolved_provider = key_provider
            elif configured_data_dir is not None:
                resolved_provider = create_persistent_dev_key_provider(
                    environment=resolved_settings.app.environment,
                    state_dir=state_dir,
                )
            else:
                resolved_provider = DevLocalKeyProvider(
                    environment=resolved_settings.app.environment,
                    metadata_state_dir=state_dir,
                )
            coordinator = writer_coordinator or PrimaryWriterCoordinator()
            resolved_backup = backup_service or BackupService(
                environment=resolved_settings.app.environment,
                db_path=db_path,
                local_staging_dir=staging_dir,
                backup_dir=backup_dir,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_rotation = rotation_manager or DekRotationManager(
                environment=resolved_settings.app.environment,
                db_path=db_path,
                state_dir=state_dir,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_monitor = storage_monitor or StorageMonitor(
                environment=resolved_settings.app.environment,
                db_path=db_path,
                key_provider=resolved_provider,
                backup_service=resolved_backup,
                writer_coordinator=coordinator,
                high_water_ratio=resolved_settings.persistence.storage_high_water_ratio,
                check_interval_sec=resolved_settings.persistence.storage_monitor_interval_sec,
                max_prune_count=resolved_settings.persistence.storage_max_prune_count,
                max_prune_seconds=resolved_settings.persistence.storage_max_prune_seconds,
            )

            application.state.key_provider = resolved_provider
            application.state.writer_coordinator = coordinator
            application.state.backup_service = resolved_backup
            application.state.rotation_manager = resolved_rotation
            application.state.storage_monitor = resolved_monitor
            application.state.db_path = db_path

            # Deterministic Phase 2 startup reconciliation order:
            # 1) restore activation -> 2) DEK rotation -> 3) schema/privacy -> 4) health probe
            resolved_backup.reconcile_restore_activation(target_db_path=db_path)
            resolved_rotation.reconcile_dek_rotation()

            conn = open_encrypted_connection(
                db_path,
                resolved_provider.get_primary_dek(),
                create_incremental_vacuum=True,
            )
            try:
                apply_migrations(conn)
                reconcile_pending_privacy_cleanup(conn, writer_lock=coordinator)
            finally:
                conn.close()

            probe = check_storage_healthy(
                db_path,
                resolved_provider.get_primary_dek(),
                writer_lock=coordinator,
                environment=resolved_settings.app.environment,
                usage_ratio_provider=db_usage_provider,
                max_usage_ratio=resolved_settings.persistence.storage_critical_usage_ratio,
            )
            runtime.database_ready = probe.healthy
            runtime.recovery_ready = probe.recovery_ready
            runtime.capacity_ok = probe.capacity_ok

            if probe.healthy and probe.recovery_ready and probe.capacity_ok:
                runtime.database_status = "ok"
                runtime.recovery_error_code = None
                runtime.ready = True
            elif not probe.recovery_ready:
                runtime.database_status = "recovery_pending"
                runtime.recovery_error_code = probe.detail_code
                runtime.ready = False
                raise StorageHealthError(
                    f"Startup recovery gate incomplete: {probe.detail_code}",
                    error_code=probe.detail_code,
                )
            else:
                runtime.database_status = "degraded"
                runtime.recovery_error_code = probe.detail_code
                runtime.ready = False

            async def _storage_monitor_loop() -> None:
                interval = resolved_settings.persistence.storage_monitor_interval_sec
                while not application.state.runtime.shutting_down:
                    try:
                        await asyncio.sleep(interval)
                    except asyncio.CancelledError:
                        raise
                    if application.state.runtime.shutting_down:
                        break
                    async with monitor_async_lock:
                        try:
                            report = await asyncio.to_thread(
                                resolved_monitor.check_and_remediate_once,
                                db_usage_provider=db_usage_provider,
                                backup_usage_provider=backup_usage_provider,
                                staging_usage_provider=staging_usage_provider,
                            )
                            runtime.monitor_last_outcome = (
                                "degraded" if report.pressure_unresolved else "ok"
                            )
                            runtime.monitor_error_code = (
                                "STORAGE_PRESSURE_UNRESOLVED"
                                if report.pressure_unresolved
                                else None
                            )
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            err_code = (
                                exc.error_code
                                if isinstance(exc, PersistenceError)
                                else "STORAGE_MONITOR_ERROR"
                            )
                            runtime.monitor_last_outcome = "failed"
                            runtime.monitor_error_code = err_code
                            log_diagnostic(
                                logger,
                                logging.ERROR,
                                "db_storage_monitor",
                                fields={"outcome": "failed", "error_code": err_code},
                            )

            if resolved_settings.persistence.storage_monitor_enabled:
                monitor_task = asyncio.create_task(
                    _storage_monitor_loop(),
                    name="homeguard-storage-monitor",
                )
                application.state.storage_monitor_task = monitor_task
            else:
                application.state.storage_monitor_task = None

            resolved_session_repo = session_repository or SessionRepository(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_safety_repo = safety_repository or SafetyRepository(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_auth_repo = AuthRepository(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_gateway = IntegrationGateway(resolved_settings.gateway)
            resolved_gmail_repo = GmailRepository(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_gmail_oauth = GmailOAuthClient(
                settings=resolved_settings.gmail,
                repository=resolved_gmail_repo,
                gateway=resolved_gateway,
            )
            resolved_gmail_sync = GmailSyncService(
                settings=resolved_settings.gmail,
                oauth_client=resolved_gmail_oauth,
                repository=resolved_gmail_repo,
                gateway=resolved_gateway,
            )
            resolved_household_repo = HouseholdRepository(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_household_repo.ensure_default_household()
            resolved_ha_adapter = HomeAssistantAdapter(
                settings=resolved_settings.home_assistant,
                gateway=resolved_gateway,
            )
            resolved_ollama_client = OllamaClient(
                settings=resolved_settings.local_ai,
                gateway=resolved_gateway,
            )
            resolved_companion_svc = CompanionService(
                household_repo=resolved_household_repo,
                ollama_client=resolved_ollama_client,
                gmail_repo=resolved_gmail_repo,
                ha_adapter=resolved_ha_adapter,
            )
            resolved_nas_service = QnapNasStorageService(resolved_settings.nas)
            if (
                resolved_settings.app.environment != EnvironmentMode.LOCAL_APPLIANCE
                and resolved_settings.security.dev_bootstrap_admin_username
                and resolved_settings.security.dev_bootstrap_admin_password
            ):
                pw_secret = resolved_settings.security.dev_bootstrap_admin_password
                resolved_auth_repo.ensure_dev_bootstrap_admin(
                    username=resolved_settings.security.dev_bootstrap_admin_username,
                    argon2_hash=hash_password(pw_secret),
                )

            demo_specs = build_demo_task_specs(resolved_settings.tasks.demo_routine_steps)
            routine_runner = DeterministicRoutineRunner(
                resolved_session_repo,
                demo_tasks=demo_specs,
            )
            fixture_audio_dir = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "audio"
            audio_bank = PreCachedAudioBank(
                fixture_audio_dir if fixture_audio_dir.is_dir() else None
            )
            audio_device = SimulatedAudioDeviceDriver()
            if resolved_settings.adapters.speech_provider == "macos_native":
                fallback_stt = (
                    SimulatedSTTProvider()
                    if resolved_settings.adapters.macos_speech_fallback_to_simulator
                    else None
                )
                stt_provider = MacOSNativeSTTProvider(
                    binary_path=resolved_settings.adapters.macos_speech_binary_path,
                    locale=resolved_settings.adapters.macos_speech_locale,
                    timeout_sec=resolved_settings.adapters.macos_speech_timeout_sec,
                    fallback_provider=fallback_stt,
                )
            else:
                stt_provider = SimulatedSTTProvider()
            shared_prompt_player = LocalAudioPlaybackAdapter(
                wav_bank=audio_bank,
                tts_provider=SimulatedTTSProvider(),
                audio_device=audio_device,
            )
            resolved_speech_worker = SpeechWorkerService(
                stt_provider=stt_provider,
                playback_port=shared_prompt_player,
                intent_provider=DeterministicIntentClassifier(),
                device_port=audio_device,
                zero_transcript_mode=resolved_settings.privacy.zero_transcript_mode,
                retain_emergency_trigger_phrase_opt_in=(
                    resolved_settings.privacy.retain_emergency_trigger_phrase_opt_in
                ),
            )
            resolved_reminder_repo = ReminderRepository(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
            )
            resolved_scheduler = ReminderScheduler(
                reminder_repository=resolved_reminder_repo,
                session_repository=resolved_session_repo,
            )
            resolved_arrival_controller = arrival_controller or ArrivalController(
                repository=resolved_session_repo,
                routine_runner=routine_runner,
                runtime_status=runtime,
                prompt_player=shared_prompt_player,
                caregiver_policy=resolved_settings.caregiver_policy,
                enforce_sensor_freshness=True,
            )
            resolved_recovery_coord = OperationalRecoveryCoordinator(
                db_path=db_path,
                key_provider=resolved_provider,
                writer_coordinator=coordinator,
                environment=resolved_settings.app.environment,
                max_usage_ratio=resolved_settings.persistence.storage_critical_usage_ratio,
                initial_degraded=not (probe.healthy and probe.recovery_ready and probe.capacity_ok),
                on_recovery_completed=resolved_arrival_controller.clear_degraded_recovery_mode,
            )
            def _on_safety_db_failure(exc: PersistenceError) -> None:
                assert resolved_arrival_controller is not None
                resolved_arrival_controller.mark_degraded_mode(exc)
                resolved_recovery_coord.enter_degraded_recovery_mode()

            resolved_safety_coordinator = safety_coordinator or SafetyCoordinator(
                repository=resolved_safety_repo,
                prompt_player=shared_prompt_player,
                context_provider=resolved_arrival_controller.get_safety_context,
                on_fsm_update=resolved_arrival_controller.update_ram_fsm_state,
                on_db_failure=_on_safety_db_failure,
                on_emergency_cleared=resolved_arrival_controller.on_emergency_cleared,
                on_help_requested=lambda sid, ts: resolved_scheduler.pause_for_help(
                    session_id=sid, paused_at_utc=ts
                ),
                on_help_resolved=lambda sid, ts: resolved_scheduler.resume_after_help(
                    session_id=sid, resumed_at_utc=ts
                ),
                caregiver_policy=resolved_settings.caregiver_policy,
            )
            resolved_arrival_controller.attach_safety_coordinator(resolved_safety_coordinator)
            resolved_arrival_controller.initialize()
            resolved_scheduler.reconcile_startup()
            resolved_voice_coordinator = VoiceTaskCoordinator(
                arrival_controller=resolved_arrival_controller,
                speech_worker=resolved_speech_worker,
                safety_coordinator=resolved_safety_coordinator,
            )
            application.state.auth_repository = resolved_auth_repo
            application.state.integration_gateway = resolved_gateway
            application.state.gmail_repository = resolved_gmail_repo
            application.state.gmail_oauth_client = resolved_gmail_oauth
            application.state.gmail_sync_service = resolved_gmail_sync
            application.state.household_repository = resolved_household_repo
            application.state.home_assistant_adapter = resolved_ha_adapter
            application.state.companion_service = resolved_companion_svc
            application.state.nas_storage_service = resolved_nas_service
            application.state.session_repository = resolved_session_repo
            application.state.safety_repository = resolved_safety_repo
            application.state.reminder_repository = resolved_reminder_repo
            application.state.reminder_scheduler = resolved_scheduler
            application.state.recovery_coordinator = resolved_recovery_coord
            application.state.speech_worker = resolved_speech_worker
            application.state.audio_device = audio_device
            application.state.stt_provider = stt_provider
            application.state.playback_adapter = shared_prompt_player
            application.state.routine_runner = routine_runner
            application.state.arrival_controller = resolved_arrival_controller
            application.state.safety_coordinator = resolved_safety_coordinator
            application.state.voice_coordinator = resolved_voice_coordinator

            if (
                resolved_settings.adapters.door_provider == "deferred_client"
                or resolved_settings.is_dev_simulator_enabled
            ):
                door_repository = DoorEventRepository(
                    db_path=db_path,
                    key_provider=resolved_provider,
                    writer_coordinator=coordinator,
                )
                if resolved_settings.adapters.door_provider == "deferred_client":
                    deferred_adapter = DeferredClientDoorAdapter(
                        config=DeferredAdapterConfig(
                            debounce_ms=resolved_settings.adapters.door_debounce_ms,
                            cooldown_seconds=resolved_settings.adapters.door_reentry_cooldown_seconds,
                            heartbeat_timeout_seconds=(
                                resolved_settings.adapters.door_heartbeat_timeout_seconds
                            ),
                        ),
                        repository=door_repository,
                    )
                    door_adapter = deferred_adapter
                    resolved_arrival_controller.attach_door_adapter(deferred_adapter)
                    active_ctx_sid, _, _ = resolved_arrival_controller.get_safety_context()
                    if active_ctx_sid is not None:
                        deferred_adapter.cooldown.set_active_session(
                            deferred_adapter.default_door_id,
                            True,
                        )
                    await deferred_adapter.start()
                elif resolved_settings.is_dev_simulator_enabled:
                    sim_adapter = SimulatorAdapter(
                        debounce_ms=resolved_settings.adapters.door_debounce_ms,
                        cooldown_seconds=resolved_settings.adapters.door_reentry_cooldown_seconds,
                        heartbeat_timeout_seconds=(
                            resolved_settings.adapters.door_heartbeat_timeout_seconds
                        ),
                        repository=door_repository,
                    )
                    door_adapter = sim_adapter
                    resolved_arrival_controller.attach_door_adapter(sim_adapter)
                    active_ctx_sid, _, _ = resolved_arrival_controller.get_safety_context()
                    if active_ctx_sid is not None:
                        sim_adapter.cooldown.set_active_session(
                            sim_adapter.default_door_id,
                            True,
                        )
                    await sim_adapter.start()
                application.state.door_repository = door_repository
                application.state.door_adapter = door_adapter

                if resolved_settings.is_dev_simulator_enabled:
                    button_adapter = ButtonSimulator(
                        long_press_threshold_ms=(
                            resolved_settings.adapters.button_long_press_threshold_ms
                        ),
                    )
                    resolved_arrival_controller.attach_button_adapter(button_adapter)
                    await button_adapter.start()
                    application.state.button_adapter = button_adapter

        except Exception as exc:
            err_code = (
                exc.error_code if isinstance(exc, PersistenceError) else "STARTUP_RECOVERY_FAILED"
            )
            runtime.ready = False
            if runtime.database_status == "unavailable":
                runtime.database_status = "recovery_failed"
            runtime.recovery_ready = False
            runtime.recovery_error_code = err_code
            log_diagnostic(
                logger,
                logging.ERROR,
                "recovery_gate_checked",
                fields={"outcome": "failed", "error_code": err_code},
            )

        log_diagnostic(
            logger,
            logging.INFO,
            "app_startup",
            fields={
                "phase": "phase-2",
                "environment": runtime.environment,
                "bind_host": runtime.bind_host,
                "port": runtime.port,
                "database_ready": runtime.database_ready,
                "lan_exposure_allowed": False,
            },
        )
        try:
            yield
        finally:
            runtime.shutting_down = True
            runtime.ready = False
            if isinstance(stt_provider, MacOSNativeSTTProvider):
                with suppress(Exception):
                    stt_provider.cancel()
            if resolved_arrival_controller is not None:
                with suppress(Exception):
                    resolved_arrival_controller.detach_adapters()
            if button_adapter is not None:
                with suppress(Exception):
                    await button_adapter.stop()
            if door_adapter is not None:
                with suppress(Exception):
                    await door_adapter.stop()
            if monitor_task is not None and not monitor_task.done():
                monitor_task.cancel()
                with suppress(asyncio.CancelledError):
                    await monitor_task
            exp_mgr = getattr(application.state, "experience_manager", None)
            if isinstance(exp_mgr, ExperienceDemoManager):
                with suppress(Exception):
                    await exp_mgr.close()
            if ephemeral_dir is not None:
                with suppress(Exception):
                    ephemeral_dir.cleanup()
            log_diagnostic(
                logger,
                logging.INFO,
                "app_shutdown",
                fields={
                    "phase": "phase-2",
                    "environment": runtime.environment,
                },
            )

    app = FastAPI(
        title="HOMEGUARD AI",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.runtime = runtime_status
    app.state.auth_repository = None
    app.state.integration_gateway = None
    app.state.gmail_repository = None
    app.state.gmail_oauth_client = None
    app.state.gmail_sync_service = None
    app.state.household_repository = None
    app.state.home_assistant_adapter = None
    app.state.companion_service = None
    app.state.auth_session_store = AuthSessionStore(
        idle_timeout_sec=float(resolved_settings.security.session_idle_timeout_sec),
        max_lifetime_sec=float(resolved_settings.security.session_max_lifetime_sec),
        step_up_ttl_sec=float(resolved_settings.security.step_up_ttl_sec),
    )
    app.state.login_rate_limiter = LoginRateLimiter()
    app.state.event_bus = EventBus()
    app.state.reminder_repository = None
    app.state.reminder_scheduler = None
    app.state.recovery_coordinator = None
    app.state.speech_worker = None
    app.state.audio_device = None
    app.state.stt_provider = None
    app.state.playback_adapter = None
    app.state.session_repository = None
    app.state.safety_repository = None
    app.state.routine_runner = None
    app.state.arrival_controller = None
    app.state.safety_coordinator = None
    app.state.voice_coordinator = None
    app.state.door_repository = None
    app.state.door_adapter = None
    app.state.button_adapter = None
    app.state.experience_manager = ExperienceDemoManager()
    app.state.guide_service = HomeguardGuideService()

    @app.middleware("http")
    async def request_audit_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.monotonic()
        response = await call_next(request)
        duration_ms = round((time.monotonic() - start) * 1000.0, 2)
        # Never log request bodies, headers, cookies, or query parameters.
        log_diagnostic(
            logger,
            logging.INFO,
            "http_request",
            fields={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        log_diagnostic(
            logger,
            logging.ERROR,
            "unhandled_error",
            fields={
                "method": request.method,
                "path": request.url.path,
                "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "outcome": "failed",
                "error_code": "UNHANDLED_SERVER_ERROR",
            },
            exc_info=exc,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(events_router)
    app.include_router(parent_router)
    app.include_router(experience_router)
    app.include_router(gmail_router)
    app.include_router(household_router)
    if resolved_settings.is_dev_simulator_enabled:
        app.include_router(dev_simulator_router)

    dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    index_file = dist_dir / "index.html"
    if index_file.is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        @app.get("/", include_in_schema=False)
        async def serve_built_frontend_root() -> FileResponse:
            return FileResponse(index_file)

    if resolved_settings.security.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved_settings.security.cors_allowed_origins),
            allow_credentials=True,
            allow_private_network=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Content-Type",
                "X-CSRF-Token",
                "Cache-Control",
                "Pragma",
                "Last-Event-ID",
            ],
        )

    return app


def _resolve_cli_settings(
    settings: HomeguardSettings,
    *,
    base_dir: Path | None = None,
) -> HomeguardSettings:
    """Attach existing persistent local_dev_data when launched via CLI in DEVELOPMENT."""
    if (
        settings.app.environment == EnvironmentMode.DEVELOPMENT
        and settings.persistence.data_dir is None
    ):
        roots = (
            [base_dir]
            if base_dir is not None
            else [Path.cwd(), Path(__file__).resolve().parents[2]]
        )
        for root in roots:
            candidate = (root / "local_dev_data").resolve()
            if (candidate / "homeguard.db").is_file():
                updated_persistence = settings.persistence.model_copy(
                    update={"data_dir": candidate}
                )
                return settings.model_copy(update={"persistence": updated_persistence})
    return settings


def main() -> None:
    """Run the HOMEGUARD AI FastAPI server with optional local TLS 1.3 transport."""
    settings = _resolve_cli_settings(load_settings())
    app = create_app(settings=settings)
    log_diagnostic(
        logging.getLogger("homeguard"),
        logging.INFO,
        "uvicorn_launch",
        fields={
            "bind_host": settings.app.bind_host,
            "port": settings.app.port,
        },
    )
    uvicorn_kwargs: dict[str, object] = {
        "host": settings.app.bind_host,
        "port": settings.app.port,
        "log_config": None,
        "access_log": False,
    }
    if settings.security.tls_enabled:
        if settings.security.tls_cert_path is None or settings.security.tls_key_path is None:
            raise ValueError("security.tls_enabled requires tls_cert_path and tls_key_path")
        uvicorn_kwargs["ssl_certfile"] = str(settings.security.tls_cert_path)
        uvicorn_kwargs["ssl_keyfile"] = str(settings.security.tls_key_path)
        uvicorn_kwargs["ssl_version"] = ssl.PROTOCOL_TLS_SERVER
    uvicorn.run(app, **uvicorn_kwargs)  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
