"""Typed configuration system for HOMEGUARD AI (Phase 1).

Supports local YAML configuration files, environment variable overrides, and
strict safety/privacy/network boundary validation. Values whose final defaults
depend on client sign-off are explicitly labeled provisional.
"""

from __future__ import annotations

import ipaddress
import os
from datetime import time
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from homeguard.domain.enums import EnvironmentMode

_VALID_TRANSCRIPT_TTLS: frozenset[int] = frozenset({0, 7, 14, 30})
_VALID_STANDARD_TRANSCRIPT_TTLS: frozenset[int] = frozenset({7, 14, 30})


class ConfigurationError(ValueError):
    """Raised when configuration file loading or validation fails."""


class AppSettings(BaseModel):
    """Core application and Phase 1 loopback-only network binding settings."""

    model_config = ConfigDict(extra="forbid")

    environment: EnvironmentMode = Field(
        default=EnvironmentMode.DEVELOPMENT,
        description="Provisional runtime environment mode.",
    )
    bind_host: str = Field(
        default="127.0.0.1",
        description="Loopback bind host; LAN exposure is gated until Phase 7 security controls.",
    )
    port: int = Field(
        default=8443,
        ge=1,
        le=65535,
        description="Local service port.",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO",
        description="Structured local log verbosity.",
    )

    @field_validator("bind_host")
    @classmethod
    def _validate_loopback_only(cls, value: str) -> str:
        candidate = value.strip()
        if candidate == "localhost":
            return candidate
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise ValueError(
                f"Invalid bind_host '{value}': Phase 1 permits only loopback addresses "
                "(127.0.0.1, ::1, localhost)."
            ) from exc
        if not ip.is_loopback:
            raise ValueError(
                f"Non-loopback bind_host '{value}' is rejected in Phase 1: LAN exposure "
                "remains gated until Phase 7 security controls (TLS/Auth/CSRF/RBAC) are built."
            )
        return candidate


class TaskDefaultsSettings(BaseModel):
    """Provisional task and reminder policy bounds (pending final client approval)."""

    model_config = ConfigDict(extra="forbid")

    reminder_interval_sec: int = Field(
        default=180,
        ge=60,
        description="Provisional default reminder interval in seconds (hard minimum: 60).",
    )
    max_reminders: int = Field(
        default=3,
        ge=1,
        le=5,
        description="Provisional max reminders per step (hard range: 1 to 5).",
    )
    evening_cutoff: time = Field(
        default=time(20, 30),
        description="Provisional local evening reminder cutoff time (default 20:30).",
    )
    help_idle_timeout_sec: int = Field(
        default=300,
        ge=60,
        description="Provisional idle timeout for HELP_INTERRUPT before escalation.",
    )
    demo_routine_steps: tuple[str, ...] = Field(
        default=(
            "Put your backpack in its place",
            "Wash your hands",
            "Drink some water",
        ),
        min_length=1,
        max_length=10,
        description="Configurable Phase 4 MVP demo routine task titles.",
    )

    @field_validator("evening_cutoff", mode="before")
    @classmethod
    def _reject_non_time_primitives(cls, value: Any) -> Any:
        if isinstance(value, bool | int | float):
            raise ValueError(
                "evening_cutoff must be a valid HH:MM[:SS] time string or datetime.time."
            )
        if isinstance(value, str):
            stripped = value.strip()
            parts = stripped.split(":")
            if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
                raise ValueError(
                    f"Invalid evening_cutoff '{value}': expected HH:MM or HH:MM:SS."
                )
        return value


class CaregiverPolicySettings(BaseModel):
    """Fail-closed caregiver authorization defaults (all denied until client approval)."""

    model_config = ConfigDict(extra="forbid")

    caregiver_accounts_enabled: bool = Field(
        default=False,
        description="Provisional flag; requires client approval before enabling caregiver role.",
    )
    allow_arrival_confirmation: bool = Field(
        default=False,
        description="Requires client approval; denied by default.",
    )
    allow_task_skip_or_verify: bool = Field(
        default=False,
        description="Requires client approval; denied by default.",
    )
    allow_pause_resume: bool = Field(
        default=False,
        description="Requires client approval; denied by default.",
    )
    allow_emergency_ack: bool = Field(
        default=False,
        description="Requires client approval; denied by default.",
    )

    @model_validator(mode="after")
    def _enforce_disabled_parent_flag(self) -> CaregiverPolicySettings:
        if not self.caregiver_accounts_enabled and (
            self.allow_arrival_confirmation
            or self.allow_task_skip_or_verify
            or self.allow_pause_resume
            or self.allow_emergency_ack
        ):
            raise ValueError(
                "Caregiver permissions cannot be enabled when caregiver_accounts_enabled is False."
            )
        return self


class PrivacySettings(BaseModel):
    """Audio, transcript, and structured-history retention boundaries."""

    model_config = ConfigDict(extra="forbid")

    audio_recording_retention_seconds: int = Field(
        default=0,
        description="v1 hard requirement: 0 seconds (zero raw audio persisted to disk).",
    )
    zero_transcript_mode: bool = Field(
        default=True,
        description="Provisional default discarding child transcripts immediately after NLU.",
    )
    transcript_ttl_days: int = Field(
        default=0,
        description="Transcript retention TTL in days (0 under Zero-Transcript, or 7/14/30).",
    )
    retain_emergency_trigger_phrase_opt_in: bool = Field(
        default=False,
        description="Explicit parent opt-in for single emergency voice phrase (default False).",
    )
    structured_history_retention_approved: bool = Field(
        default=False,
        description="Client approval gate for automated structured SESSION_EVENTS retention.",
    )
    structured_history_ttl_days: int | None = Field(
        default=None,
        description="Must remain None until structured_history_retention_approved is True.",
    )

    @field_validator("audio_recording_retention_seconds")
    @classmethod
    def _require_zero_audio_retention(cls, value: int) -> int:
        if value != 0:
            raise ValueError(
                "v1 architecture prohibits saving raw audio to disk: "
                "audio_recording_retention_seconds must be 0."
            )
        return value

    @field_validator("transcript_ttl_days")
    @classmethod
    def _validate_transcript_ttl(cls, value: int) -> int:
        if value not in _VALID_TRANSCRIPT_TTLS:
            raise ValueError(
                f"Invalid transcript_ttl_days={value}: allowed values are 0, 7, 14, or 30."
            )
        return value

    @model_validator(mode="after")
    def _validate_cross_privacy_rules(self) -> PrivacySettings:
        if (
            not self.zero_transcript_mode
            and self.transcript_ttl_days not in _VALID_STANDARD_TRANSCRIPT_TTLS
        ):
            raise ValueError(
                "When zero_transcript_mode is False, transcript_ttl_days must be 7, 14, or 30."
            )
        if (
            self.zero_transcript_mode
            and not self.retain_emergency_trigger_phrase_opt_in
            and self.transcript_ttl_days != 0
        ):
            raise ValueError(
                "When zero_transcript_mode is True and emergency phrase opt-in is False, "
                "transcript_ttl_days must be 0."
            )
        if (
            self.structured_history_ttl_days is not None
            and not self.structured_history_retention_approved
        ):
            raise ValueError(
                "structured_history_ttl_days cannot be set before explicit client sign-off "
                "(structured_history_retention_approved=True)."
            )
        if self.structured_history_ttl_days is not None and self.structured_history_ttl_days <= 0:
            raise ValueError("structured_history_ttl_days must be positive when configured.")
        return self


class _DictSettingsSource(PydanticBaseSettingsSource):
    """In-memory dictionary source used for YAML config and flat env bridge."""

    def __init__(self, settings_cls: type[BaseSettings], data: dict[str, Any]) -> None:
        super().__init__(settings_cls)
        self._data = data

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        value = self._data.get(field_name)
        return value, field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._data)


def _read_yaml_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigurationError(f"Configuration file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Malformed YAML in configuration file {path}: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigurationError(
            f"Configuration file {path} must contain a top-level YAML mapping."
        )
    return {str(k): v for k, v in raw.items()}


def _build_flat_env_bridge() -> dict[str, Any]:
    """Support `.env.example` top-level keys without masking nested `HOMEGUARD_APP__*`."""
    app_overrides: dict[str, Any] = {}
    if "HOMEGUARD_ENV" in os.environ and "HOMEGUARD_APP__ENVIRONMENT" not in os.environ:
        app_overrides["environment"] = os.environ["HOMEGUARD_ENV"]
    if "HOMEGUARD_BIND_HOST" in os.environ and "HOMEGUARD_APP__BIND_HOST" not in os.environ:
        app_overrides["bind_host"] = os.environ["HOMEGUARD_BIND_HOST"]
    if "HOMEGUARD_PORT" in os.environ and "HOMEGUARD_APP__PORT" not in os.environ:
        app_overrides["port"] = os.environ["HOMEGUARD_PORT"]

    data: dict[str, Any] = {}
    if app_overrides:
        data["app"] = app_overrides
    if (
        "HOMEGUARD_CORS_ALLOWED_ORIGINS" in os.environ
        and "HOMEGUARD_SECURITY__CORS_ALLOWED_ORIGINS" not in os.environ
    ):
        raw_origins = [
            item.strip()
            for item in os.environ["HOMEGUARD_CORS_ALLOWED_ORIGINS"].split(",")
            if item.strip()
        ]
        if raw_origins:
            data["security"] = {"cors_allowed_origins": raw_origins}
    if "HOMEGUARD_DEV_DB_KEY_PLACEHOLDER" in os.environ:
        data["dev_db_key_placeholder"] = os.environ["HOMEGUARD_DEV_DB_KEY_PLACEHOLDER"]

    ha_overrides: dict[str, Any] = {}
    if (
        "HOMEGUARD_HA_BASE_URL" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__BASE_URL" not in os.environ
    ):
        ha_overrides["base_url"] = os.environ["HOMEGUARD_HA_BASE_URL"]
    elif (
        "HOME_ASSISTANT_URL" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__BASE_URL" not in os.environ
    ):
        ha_overrides["base_url"] = os.environ["HOME_ASSISTANT_URL"]

    if (
        "HOMEGUARD_HA_TOKEN" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__TOKEN" not in os.environ
    ):
        ha_overrides["token"] = os.environ["HOMEGUARD_HA_TOKEN"]
    elif (
        "HOME_ASSISTANT_TOKEN" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__TOKEN" not in os.environ
    ):
        ha_overrides["token"] = os.environ["HOME_ASSISTANT_TOKEN"]

    if (
        "HOMEGUARD_HA_MEROSS_ENTITY_ID" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__MEROSS_ENTITY_ID" not in os.environ
    ):
        raw_meross = os.environ["HOMEGUARD_HA_MEROSS_ENTITY_ID"].strip()
        if raw_meross:
            ha_overrides["meross_entity_id"] = raw_meross

    if (
        "HOMEGUARD_HA_ALLOWED_SWITCH_IDS" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__ALLOWED_SWITCH_ENTITY_IDS" not in os.environ
    ):
        raw_allowed = [
            item.strip()
            for item in os.environ["HOMEGUARD_HA_ALLOWED_SWITCH_IDS"].split(",")
            if item.strip()
        ]
        if raw_allowed:
            ha_overrides["allowed_switch_entity_ids"] = tuple(dict.fromkeys(raw_allowed))

    if (
        "HOMEGUARD_HA_ENABLED" in os.environ
        and "HOMEGUARD_HOME_ASSISTANT__ENABLED" not in os.environ
    ):
        ha_overrides["enabled"] = os.environ["HOMEGUARD_HA_ENABLED"]
    elif (
        ha_overrides.get("base_url")
        and ha_overrides.get("token")
        and "HOMEGUARD_HOME_ASSISTANT__ENABLED" not in os.environ
    ):
        ha_overrides["enabled"] = True

    if ha_overrides:
        data["home_assistant"] = ha_overrides
    return data


class PersistenceSettings(BaseModel):
    """Phase 2 encrypted persistence, backup pruning, and storage monitor settings."""

    model_config = ConfigDict(extra="forbid")

    data_dir: Path | None = Field(
        default=None,
        description="Root directory for DB, local staging, backups, & rotation state.",
    )
    storage_monitor_enabled: bool = Field(
        default=True,
        description="Enable periodic StorageMonitor background remediation task.",
    )
    storage_monitor_interval_sec: float = Field(
        default=900.0,
        ge=0.05,
        le=86400.0,
        description="Storage monitor evaluation interval in seconds.",
    )
    storage_high_water_ratio: float = Field(
        default=0.85,
        gt=0.0,
        lt=1.0,
        description="Filesystem ratio above which staging cleanup and backup pruning trigger.",
    )
    storage_critical_usage_ratio: float = Field(
        default=0.98,
        gt=0.0,
        le=1.0,
        description="Filesystem ratio above which storage health fails closed.",
    )
    storage_max_prune_count: int = Field(
        default=10,
        ge=1,
        le=1000,
        description="Maximum verified backup pairs deleted per automatic prune cycle.",
    )
    storage_max_prune_seconds: float = Field(
        default=10.0,
        gt=0.0,
        le=300.0,
        description="Maximum wall-clock time budget per automatic prune cycle.",
    )

    @model_validator(mode="after")
    def _validate_thresholds(self) -> PersistenceSettings:
        if self.storage_critical_usage_ratio <= self.storage_high_water_ratio:
            raise ValueError(
                "storage_critical_usage_ratio must exceed storage_high_water_ratio."
            )
        return self


class AdaptersSettings(BaseModel):
    """Phase 3 smart-door and physical-button adapter configuration."""

    model_config = ConfigDict(extra="forbid")

    door_debounce_ms: int = Field(
        default=750,
        ge=500,
        le=1500,
        description="Contact debouncing window in milliseconds (500-1500 ms).",
    )
    door_reentry_cooldown_seconds: float = Field(
        default=120.0,
        ge=0.0,
        le=3600.0,
        description="Active-session re-entry cooldown window in seconds (default 120s).",
    )
    door_heartbeat_timeout_seconds: float = Field(
        default=300.0,
        gt=0.0,
        le=3600.0,
        description="Heartbeat age threshold in seconds before DOOR_ADAPTER_OFFLINE.",
    )
    button_long_press_threshold_ms: float = Field(
        default=3000.0,
        ge=1000.0,
        le=15000.0,
        description="Minimum physical hold duration in ms for emergency long-press.",
    )
    enable_dev_simulator: bool | None = Field(
        default=None,
        description=(
            "Controls dev simulator endpoints and adapters. Defaults to enabled in "
            "DEVELOPMENT/TEST and disabled/forbidden in LOCAL_APPLIANCE."
        ),
    )
    door_provider: Literal["simulator", "home_assistant", "deferred_client"] = Field(
        default="simulator",
        description=(
            "Door adapter provider selection. Defaults to simulator; home_assistant connects over "
            "local HA REST/WebSocket; deferred_client fails closed as OFFLINE until client spec."
        ),
    )
    speech_provider: Literal["simulator", "macos_native"] = Field(
        default="simulator",
        description=(
            "Local STT implementation behind STTProvider. Defaults to simulator; "
            "macos_native is an opt-in macOS subprocess adapter."
        ),
    )
    macos_speech_binary_path: Path | None = Field(
        default=None,
        description="Optional path to compiled homeguard-macos-speech executable.",
    )
    macos_speech_locale: str = Field(
        default="en-US",
        min_length=2,
        max_length=16,
        description="Locale passed to on-device macOS Speech recognizer.",
    )
    macos_speech_timeout_sec: float = Field(
        default=15.0,
        ge=1.0,
        le=30.0,
        description="Bounded execution timeout in seconds for macOS Speech subprocess.",
    )
    macos_speech_fallback_to_simulator: bool = Field(
        default=True,
        description="Fall back to SimulatedSTTProvider in degraded mode if macOS STT fails.",
    )


class SecuritySettings(BaseModel):
    """Phase 7 parent authentication, session expiry, step-up, and TLS 1.3 settings."""

    model_config = ConfigDict(extra="forbid")

    tls_enabled: bool = Field(
        default=False,
        description="Enable TLS 1.3 serving using local cert/key files.",
    )
    tls_cert_path: Path | None = Field(
        default=None,
        description="Local TLS certificate PEM path when tls_enabled is True.",
    )
    tls_key_path: Path | None = Field(
        default=None,
        description="Local TLS private key PEM path when tls_enabled is True.",
    )
    session_idle_timeout_sec: int = Field(
        default=1800,
        ge=60,
        le=86400,
        description="Authenticated parent session idle expiration (default 30 min).",
    )
    session_max_lifetime_sec: int = Field(
        default=43200,
        ge=300,
        le=86400,
        description="Authenticated parent session max lifetime (default 12 h).",
    )
    step_up_ttl_sec: int = Field(
        default=300,
        ge=30,
        le=900,
        description="Step-up re-authentication TTL for critical actions (default 5 min).",
    )
    dev_bootstrap_admin_username: str = Field(
        default="parent",
        min_length=1,
        description="Dev/test initial ADMIN_PARENT username (never seeded in LOCAL_APPLIANCE).",
    )
    dev_bootstrap_admin_password: str | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Optional dev/test initial password (forbidden in LOCAL_APPLIANCE).",
    )
    cors_allowed_origins: tuple[str, ...] = Field(
        default=(),
        description=(
            "Explicit trusted frontend origins (e.g. https://homeguard-roan.vercel.app) "
            "permitted to make credentialed CORS requests; wildcards prohibited."
        ),
    )
    session_cookie_samesite: Literal["lax", "strict", "none"] | None = Field(
        default=None,
        description=(
            "Override session cookie SameSite policy (auto-selects 'none' for cross-site HTTPS)."
        ),
    )
    session_cookie_secure: bool | None = Field(
        default=None,
        description="Override session cookie Secure flag (required True when SameSite='none').",
    )

    @field_validator("cors_allowed_origins")
    @classmethod
    def _validate_cors_origins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        from urllib.parse import urlparse

        cleaned: list[str] = []
        for origin in value:
            candidate = origin.strip().rstrip("/")
            if not candidate:
                continue
            if candidate == "*":
                raise ValueError("Wildcard '*' CORS origin is prohibited with session credentials.")
            parsed = urlparse(candidate)
            host = (parsed.hostname or "").lower()
            if parsed.scheme not in {"http", "https"} or not host:
                raise ValueError(f"Invalid CORS origin '{origin}': expected http(s)://host.")
            if parsed.username or parsed.password:
                raise ValueError(f"CORS origin '{origin}' must not include credentials.")
            if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
                raise ValueError(f"CORS origin '{origin}' must not include a path or query.")
            if parsed.scheme == "http" and host not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError(
                    f"Non-loopback CORS origin '{origin}' must use https://."
                )
            cleaned.append(f"{parsed.scheme.lower()}://{parsed.netloc.lower()}")
        return tuple(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def _validate_tls_and_cookie_settings(self) -> SecuritySettings:
        if self.tls_enabled and (self.tls_cert_path is None or self.tls_key_path is None):
            raise ValueError(
                "tls_cert_path and tls_key_path are required when security.tls_enabled is True."
            )
        if self.session_cookie_samesite == "none" and self.session_cookie_secure is False:
            raise ValueError("session_cookie_samesite='none' requires Secure cookies.")
        return self

    @property
    def has_cross_site_https_origins(self) -> bool:
        """Return True when any configured CORS origin is a non-loopback HTTPS frontend."""
        from urllib.parse import urlparse

        for origin in self.cors_allowed_origins:
            parsed = urlparse(origin)
            host = (parsed.hostname or "").lower()
            if parsed.scheme == "https" and host not in {"127.0.0.1", "localhost", "::1"}:
                return True
        return False


class GmailSettings(BaseModel):
    """Local-first Gmail OAuth 2.0 (readonly + send), incremental sync & notification settings."""

    model_config = ConfigDict(extra="forbid")

    client_id: str | None = Field(
        default=None,
        description="Google OAuth 2.0 client_id configured by the parent.",
    )
    client_secret: SecretStr | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Optional Google OAuth 2.0 client_secret (never serialized or logged).",
    )
    redirect_uri: str = Field(
        default="http://127.0.0.1:5173/api/integrations/gmail/callback",
        min_length=8,
        max_length=256,
        description="OAuth 2.0 callback URI registered in Google Cloud Console.",
    )
    dedicated_account_email: str = Field(
        default="guardhome76@gmail.com",
        min_length=5,
        max_length=254,
        description="Required dedicated HOMEGUARD Gmail account email verified at OAuth callback.",
    )
    trusted_senders: tuple[str, ...] = Field(
        default=(),
        description="Approved parent / trusted sender emails allowed to emit GMAIL_INCOMING_EMAIL.",
    )
    authorized_recipients: tuple[str, ...] = Field(
        default=(),
        description="Authorized parent inbox emails allowed to receive HOMEGUARD notifications.",
    )
    max_messages_per_sync: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Maximum Gmail messages fetched per sync page batch (default 20).",
    )
    sync_lookback_days: int = Field(
        default=14,
        ge=1,
        le=60,
        description="Gmail search window in days for fallback queries.",
    )
    sync_interval_seconds: int = Field(
        default=300,
        ge=60,
        le=3600,
        description="Scheduled incremental history sync interval in seconds (v1).",
    )
    notification_rate_limit_per_hour: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Maximum outbound alert emails allowed per hour.",
    )
    notification_dedup_window_sec: int = Field(
        default=900,
        ge=30,
        le=86400,
        description="Deduplication cooldown window in seconds for identical notifications.",
    )
    request_timeout_sec: float = Field(
        default=10.0,
        ge=1.0,
        le=30.0,
        description="Bounded HTTPS timeout in seconds for OAuth & Gmail API requests.",
    )
    authorize_trusted_content_retrieval: bool = Field(
        default=False,
        description=(
            "Explicit parent opt-in to fetch format=full strictly in memory for verified trusted "
            "senders during sync; untrusted senders always remain metadata-only and raw bodies "
            "are never persisted or logged."
        ),
    )

    @field_validator("dedicated_account_email", mode="before")
    @classmethod
    def _normalize_dedicated_email(cls, value: Any) -> str:
        cleaned = str(value or "guardhome76@gmail.com").strip().lower()
        if "@" not in cleaned:
            raise ValueError("dedicated_account_email must be a valid email address.")
        return cleaned

    @field_validator("trusted_senders", "authorized_recipients", mode="before")
    @classmethod
    def _parse_email_tuple(cls, value: Any) -> tuple[str, ...]:
        if value is None or value == "":
            return ()
        items = value.split(",") if isinstance(value, str) else list(value)
        cleaned = [
            str(item).strip().lower()
            for item in items
            if str(item).strip() and "@" in str(item)
        ]
        return tuple(dict.fromkeys(cleaned))

    @property
    def oauth_configured(self) -> bool:
        """Return True when a Google OAuth 2.0 client_id has been configured."""
        return bool(self.client_id and self.client_id.strip())


class HomeAssistantSettings(BaseModel):
    """Local Home Assistant REST and WebSocket integration configuration (host/LAN only)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False,
        description="Enable live Home Assistant REST & WebSocket integration.",
    )
    base_url: str | None = Field(
        default=None,
        description="Local Home Assistant base URL (e.g. http://127.0.0.1:8123 or LAN host).",
    )
    token: SecretStr | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Long-lived Home Assistant token (never logged or returned to UI).",
    )
    verify_tls: bool = Field(default=True)
    request_timeout_sec: float = Field(default=5.0, ge=1.0, le=30.0)
    connect_timeout_sec: float = Field(default=5.0, ge=0.5, le=30.0)
    stale_event_timeout_sec: float = Field(
        default=300.0,
        ge=5.0,
        le=3600.0,
        description="Maximum allowed age in seconds before lock/door state is marked stale.",
    )
    ws_reconnect_base_delay_sec: float = Field(default=1.0, ge=0.05, le=30.0)
    ws_reconnect_max_delay_sec: float = Field(default=30.0, ge=0.5, le=300.0)
    ws_heartbeat_interval_sec: float = Field(default=30.0, ge=5.0, le=120.0)
    lock_entity_id: str | None = Field(
        default=None,
        description="Optional explicit HA lock entity ID; auto-discovered if omitted.",
    )
    door_entity_id: str | None = Field(
        default=None,
        description="Optional HA door contact binary_sensor entity ID (never inferred from lock).",
    )
    battery_entity_id: str | None = Field(
        default=None,
        description="Optional HA battery sensor entity ID paired with the smart lock.",
    )
    availability_entity_id: str | None = Field(
        default=None,
        description="Optional HA availability status entity ID (e.g. input_select or sensor).",
    )
    meross_entity_id: str | None = Field(
        default=None,
        description=(
            "Optional HA entity ID for the Meross MSS110 smart plug "
            "(discovered dynamically from Home Assistant if omitted)."
        ),
    )
    allowed_switch_entity_ids: tuple[str, ...] = Field(
        default=(),
        description=(
            "Explicit allowlist of HA switch entity IDs permitted for authorized ON/OFF actions."
        ),
    )
    lock_monitoring_only: bool = Field(
        default=True,
        description="Keep lock monitoring-only by default (no automatic or unauthorized unlock).",
    )

    @field_validator("meross_entity_id")
    @classmethod
    def _validate_meross_entity_id(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        if "." not in cleaned or cleaned.startswith("lock."):
            raise ValueError(
                "meross_entity_id must be a valid non-lock Home Assistant entity ID "
                "(e.g. switch.<object_id>)."
            )
        return cleaned

    @field_validator("allowed_switch_entity_ids", mode="before")
    @classmethod
    def _validate_allowed_switch_ids(cls, value: Any) -> tuple[str, ...]:
        if value is None or value == "":
            return ()
        items = value.split(",") if isinstance(value, str) else list(value)
        cleaned: list[str] = []
        for item in items:
            cand = str(item).strip()
            if not cand:
                continue
            if "." not in cand or not cand.startswith("switch."):
                raise ValueError(
                    "allowed_switch_entity_ids entries must be valid 'switch.*' entity IDs."
                )
            cleaned.append(cand)
        return tuple(dict.fromkeys(cleaned))


class MatterSettings(BaseModel):
    """Local Matter Server WebSocket integration settings (private LAN/loopback only)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False,
        description="Enable live local Python Matter Server WebSocket bridge integration.",
    )
    server_url: str | None = Field(
        default=None,
        description="Loopback or private LAN Matter WebSocket URL (e.g. ws://127.0.0.1:5580/ws).",
    )
    verify_tls: bool = Field(default=True)
    request_timeout_sec: float = Field(default=5.0, ge=1.0, le=30.0)


class LocalAiSettings(BaseModel):
    """Local Ollama + Qwen inference configuration (cloud LLM URLs rejected)."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["ollama", "deterministic_fallback"] = Field(
        default="ollama",
        description="Local model provider; degrades to deterministic fallback when offline.",
    )
    ollama_base_url: str = Field(
        default="http://127.0.0.1:11434",
        description="Loopback or private LAN Ollama server base URL.",
    )
    model_name: str = Field(
        default="qwen3:8b",
        min_length=2,
        max_length=128,
        description="Local Ollama Qwen3 model tag (e.g. qwen3:8b, qwen3:4b, qwen3).",
    )
    use_apple_gpu: bool = Field(
        default=True,
        description="Enable Apple Silicon Metal GPU offload when running on macOS arm64.",
    )
    request_timeout_sec: float = Field(default=12.0, ge=1.0, le=60.0)

    @field_validator("ollama_base_url")
    @classmethod
    def _reject_public_cloud_llm_urls(cls, value: str) -> str:
        from urllib.parse import urlparse

        parsed = urlparse(value.strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or not host:
            raise ValueError("ollama_base_url must be a valid local HTTP/HTTPS URL.")
        if host not in {"localhost", "127.0.0.1", "::1"}:
            try:
                ip = ipaddress.ip_address(host)
                if not (ip.is_loopback or ip.is_private):
                    raise ValueError(
                        "Public external LLM endpoints are prohibited; use loopback or private LAN."
                    )
            except ValueError as exc:
                if not host.endswith(".local"):
                    raise ValueError(
                        "Public external LLM hostnames are prohibited; use loopback or .local LAN."
                    ) from exc
        return value.strip().rstrip("/")


class IntegrationGatewaySettings(BaseModel):
    """Default-deny outbound Integration Gateway policy."""

    model_config = ConfigDict(extra="forbid")

    offline_mode: bool = Field(
        default=False,
        description="Explicit parent/operator offline kill-switch blocking all external egress.",
    )
    allow_outbound_integrations: bool = Field(
        default=True,
        description="Permit only explicitly allowlisted external endpoints when online.",
    )
    allowed_external_hosts: tuple[str, ...] = Field(
        default=(
            "accounts.google.com",
            "oauth2.googleapis.com",
            "gmail.googleapis.com",
        ),
        description="Strictly allowlisted external integration hostnames.",
    )


class QnapNasSettings(BaseModel):
    """Optional QNAP NAS TS-231P LAN mount & least-privilege household vault config."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False,
        description="Enable QNAP NAS encrypted backup sync & household vault indexing.",
    )
    mount_path: Path | None = Field(
        default=None,
        description="Local macOS SMB/NFS mount point (e.g. /Volumes/HomeguardVault).",
    )
    host: str | None = Field(
        default=None,
        description="Private LAN IP or .local hostname of QNAP TS-231P (never public internet).",
    )
    share_name: str = Field(default="HomeguardVault", min_length=1, max_length=64)
    dedicated_account: str = Field(
        default="homeguard_backup",
        min_length=2,
        max_length=64,
        description="Least-privilege NAS SMB account dedicated to HOMEGUARD.",
    )

    @field_validator("host")
    @classmethod
    def _validate_private_nas_host(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        candidate = value.strip().lower()
        if candidate in {"localhost", "127.0.0.1", "::1"} or candidate.endswith(".local"):
            return candidate
        try:
            ip = ipaddress.ip_address(candidate)
            if ip.is_loopback or ip.is_private:
                return candidate
        except ValueError:
            pass
        raise ValueError(
            "QNAP NAS host must be a private LAN IP, loopback address, or .local hostname."
        )


class HomeguardSettings(BaseSettings):
    """Top-level validated settings for HOMEGUARD AI."""

    model_config = SettingsConfigDict(
        env_prefix="HOMEGUARD_",
        env_nested_delimiter="__",
        extra="forbid",
    )

    app: AppSettings = Field(default_factory=AppSettings)
    tasks: TaskDefaultsSettings = Field(default_factory=TaskDefaultsSettings)
    caregiver_policy: CaregiverPolicySettings = Field(default_factory=CaregiverPolicySettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    persistence: PersistenceSettings = Field(default_factory=PersistenceSettings)
    adapters: AdaptersSettings = Field(default_factory=AdaptersSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    gmail: GmailSettings = Field(default_factory=GmailSettings)
    home_assistant: HomeAssistantSettings = Field(default_factory=HomeAssistantSettings)
    matter: MatterSettings = Field(default_factory=MatterSettings)
    local_ai: LocalAiSettings = Field(default_factory=LocalAiSettings)
    gateway: IntegrationGatewaySettings = Field(default_factory=IntegrationGatewaySettings)
    nas: QnapNasSettings = Field(default_factory=QnapNasSettings)
    dev_db_key_placeholder: SecretStr | None = Field(default=None, exclude=True, repr=False)
    config_file: Path | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _validate_simulator_environment_boundary(self) -> HomeguardSettings:
        if (
            self.app.environment == EnvironmentMode.LOCAL_APPLIANCE
            and self.adapters.enable_dev_simulator is True
        ):
            raise ValueError("Dev simulator cannot be enabled in LOCAL_APPLIANCE mode.")
        if (
            self.app.environment == EnvironmentMode.LOCAL_APPLIANCE
            and self.security.dev_bootstrap_admin_password is not None
        ):
            raise ValueError(
                "dev_bootstrap_admin_password cannot be configured in LOCAL_APPLIANCE mode."
            )
        return self

    @property
    def is_dev_simulator_enabled(self) -> bool:
        """Return True only in DEVELOPMENT/TEST when simulator controls are enabled."""
        if self.app.environment not in (EnvironmentMode.DEVELOPMENT, EnvironmentMode.TEST):
            return False
        return self.adapters.enable_dev_simulator is not False


def _parse_dotenv_file(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from a local dotenv file without executing shell code."""
    entries: dict[str, str] = {}
    if not path.is_file():
        return entries
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, value = line.split("=", 1)
        clean_key = key.strip()
        if not clean_key:
            continue
        clean_val = value.strip()
        if (
            len(clean_val) >= 2
            and clean_val[0] == clean_val[-1]
            and clean_val[0] in {'"', "'"}
        ):
            clean_val = clean_val[1:-1]
        entries[clean_key] = clean_val
    return entries


def _load_dotenv_defaults() -> None:
    """Populate unset HOMEGUARD_* vars from local `.env` (never overriding explicit OS env).

    Skipped when running under TEST mode so unit/integration tests remain isolated from
    developer local credentials.
    """
    active_env = (
        os.environ.get("HOMEGUARD_APP__ENVIRONMENT")
        or os.environ.get("HOMEGUARD_ENV")
        or ""
    ).strip().lower()
    if active_env == EnvironmentMode.TEST.value:
        return

    explicit_env_file = os.environ.get("HOMEGUARD_ENV_FILE", "").strip()
    if explicit_env_file:
        candidates = [Path(explicit_env_file).expanduser()]
    else:
        repo_root = Path(__file__).resolve().parents[3]
        candidates = [Path.cwd() / ".env", repo_root / ".env"]

    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        for key, value in _parse_dotenv_file(resolved).items():
            # Only populate HOMEGUARD_* keys and never override explicit shell/env values.
            if key.startswith("HOMEGUARD_") and key not in os.environ and value != "":
                os.environ[key] = value


def load_settings(config_path: Path | str | None = None) -> HomeguardSettings:
    """Load settings from optional YAML file, local `.env` defaults, plus OS env overrides."""
    _load_dotenv_defaults()
    resolved_path: Path | None = None
    if config_path is not None:
        resolved_path = Path(config_path)
    elif env_cfg := os.environ.get("HOMEGUARD_CONFIG_FILE"):
        resolved_path = Path(env_cfg)

    yaml_data = _read_yaml_file(resolved_path) if resolved_path is not None else {}
    flat_env_data = _build_flat_env_bridge()

    class _ConfiguredSettings(HomeguardSettings):
        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            return (
                init_settings,
                env_settings,
                _DictSettingsSource(settings_cls, flat_env_data),
                _DictSettingsSource(settings_cls, yaml_data),
                file_secret_settings,
            )

    try:
        return _ConfiguredSettings(config_file=resolved_path)
    except ValidationError as exc:
        raise ConfigurationError(f"Invalid HOMEGUARD configuration: {exc}") from exc
