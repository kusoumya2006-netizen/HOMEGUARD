from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from homeguard.config.settings import (
    ConfigurationError,
    HomeguardSettings,
    load_settings,
)
from homeguard.domain.enums import EnvironmentMode


def _isolated_load(
    monkeypatch: pytest.MonkeyPatch,
    config_path: Path | None = None,
) -> HomeguardSettings:
    for key in (
        "HOMEGUARD_ENV",
        "HOMEGUARD_BIND_HOST",
        "HOMEGUARD_PORT",
        "HOMEGUARD_DEV_DB_KEY_PLACEHOLDER",
        "HOMEGUARD_APP__ENVIRONMENT",
        "HOMEGUARD_APP__BIND_HOST",
        "HOMEGUARD_APP__PORT",
        "HOMEGUARD_TASKS__REMINDER_INTERVAL_SEC",
        "HOMEGUARD_TASKS__MAX_REMINDERS",
        "HOMEGUARD_TASKS__EVENING_CUTOFF",
        "HOMEGUARD_PRIVACY__AUDIO_RECORDING_RETENTION_SECONDS",
        "HOMEGUARD_PRIVACY__TRANSCRIPT_TTL_DAYS",
        "HOMEGUARD_PRIVACY__ZERO_TRANSCRIPT_MODE",
        "HOMEGUARD_PRIVACY__STRUCTURED_HISTORY_TTL_DAYS",
        "HOMEGUARD_CAREGIVER_POLICY__ALLOW_TASK_SKIP_OR_VERIFY",
        "HOMEGUARD_CORS_ALLOWED_ORIGINS",
        "HOMEGUARD_SECURITY__CORS_ALLOWED_ORIGINS",
    ):
        monkeypatch.delenv(key, raising=False)
    return load_settings(config_path)


def test_load_example_yaml_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    example_yaml = repo_root / "config" / "homeguard.example.yaml"
    settings = _isolated_load(monkeypatch, example_yaml)

    assert settings.app.environment == EnvironmentMode.DEVELOPMENT
    assert settings.app.bind_host == "127.0.0.1"
    assert settings.app.port == 8443
    assert settings.tasks.reminder_interval_sec == 180
    assert settings.tasks.max_reminders == 3
    assert settings.tasks.evening_cutoff == datetime.time(20, 30)
    assert settings.caregiver_policy.caregiver_accounts_enabled is False
    assert settings.caregiver_policy.allow_arrival_confirmation is False
    assert settings.caregiver_policy.allow_task_skip_or_verify is False
    assert settings.caregiver_policy.allow_pause_resume is False
    assert settings.caregiver_policy.allow_emergency_ack is False
    assert settings.privacy.audio_recording_retention_seconds == 0
    assert settings.privacy.zero_transcript_mode is True
    assert settings.privacy.transcript_ttl_days == 0
    assert settings.privacy.structured_history_retention_approved is False
    assert settings.privacy.structured_history_ttl_days is None


def test_rejects_missing_explicit_config_path(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.yaml"
    with pytest.raises(ConfigurationError, match="not found|does_not_exist"):
        load_settings(missing)


@pytest.mark.parametrize("bad_interval", [0, 30, 59])
def test_rejects_short_reminder_interval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_interval: int,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(f"tasks:\n  reminder_interval_sec: {bad_interval}\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


@pytest.mark.parametrize("bad_max", [0, 6, -1])
def test_rejects_out_of_range_max_reminders(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_max: int,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(f"tasks:\n  max_reminders: {bad_max}\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


@pytest.mark.parametrize("bad_cutoff", ['"25:00"', '"invalid"', "123", "true"])
def test_rejects_invalid_evening_cutoff(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_cutoff: str,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(f"tasks:\n  evening_cutoff: {bad_cutoff}\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


@pytest.mark.parametrize("bad_host", ["0.0.0.0", "192.168.1.10", "example.com"])
def test_rejects_non_loopback_bind_host(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bad_host: str,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(f'app:\n  bind_host: "{bad_host}"\n', encoding="utf-8")
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


def test_accepts_localhost_bind_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text('app:\n  bind_host: "localhost"\n', encoding="utf-8")
    settings = _isolated_load(monkeypatch, cfg)
    assert settings.app.bind_host == "localhost"


def test_rejects_caregiver_permissions_without_approval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "caregiver_policy:\n"
        "  caregiver_accounts_enabled: false\n"
        "  allow_task_skip_or_verify: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


def test_rejects_non_zero_audio_retention(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("privacy:\n  audio_recording_retention_seconds: 5\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


def test_rejects_invalid_transcript_ttl_days(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "privacy:\n  zero_transcript_mode: false\n  transcript_ttl_days: 10\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


def test_rejects_structured_history_ttl_without_approval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "privacy:\n"
        "  structured_history_retention_approved: false\n"
        "  structured_history_ttl_days: 30\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError):
        _isolated_load(monkeypatch, cfg)


def test_env_overrides_and_secret_exclusion(monkeypatch: pytest.MonkeyPatch) -> None:
    _isolated_load(monkeypatch, None)
    monkeypatch.setenv("HOMEGUARD_ENV", "test")
    monkeypatch.setenv("HOMEGUARD_BIND_HOST", "::1")
    monkeypatch.setenv("HOMEGUARD_PORT", "9443")
    monkeypatch.setenv("HOMEGUARD_TASKS__REMINDER_INTERVAL_SEC", "120")
    monkeypatch.setenv("HOMEGUARD_DEV_DB_KEY_PLACEHOLDER", "super-secret-placeholder-value")

    settings = load_settings(None)
    assert settings.app.environment == EnvironmentMode.TEST
    assert settings.app.bind_host == "::1"
    assert settings.app.port == 9443
    assert settings.tasks.reminder_interval_sec == 120
    assert settings.dev_db_key_placeholder is not None
    assert settings.dev_db_key_placeholder.get_secret_value() == "super-secret-placeholder-value"

    dumped = settings.model_dump()
    assert "dev_db_key_placeholder" not in dumped
    assert "super-secret-placeholder-value" not in repr(settings)


def test_cors_allowed_origins_comma_separated_trimming_and_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _isolated_load(monkeypatch, None)
    monkeypatch.setenv(
        "HOMEGUARD_CORS_ALLOWED_ORIGINS",
        " https://homeguard-roan.vercel.app/ , , "
        "HTTPS://homeguard-pl05g8l5p-kusoumya2006-netizens-projects.vercel.app/ , "
        "https://homeguard-roan.vercel.app ",
    )

    settings = load_settings(None)
    assert settings.security.cors_allowed_origins == (
        "https://homeguard-roan.vercel.app",
        "https://homeguard-pl05g8l5p-kusoumya2006-netizens-projects.vercel.app",
    )
    assert settings.security.has_cross_site_https_origins is True

    monkeypatch.setenv("HOMEGUARD_CORS_ALLOWED_ORIGINS", "https://homeguard-roan.vercel.app, *")
    with pytest.raises(ConfigurationError, match="Wildcard"):
        load_settings(None)

    monkeypatch.setenv("HOMEGUARD_CORS_ALLOWED_ORIGINS", "http://homeguard-roan.vercel.app")
    with pytest.raises(ConfigurationError, match="must use https://"):
        load_settings(None)


def test_dotenv_defaults_load_gmail_without_overriding_os_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local .env populates unset HOMEGUARD_* keys (including Gmail) except in TEST mode."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "HOMEGUARD_GMAIL__CLIENT_ID=dotenv-client-id.apps.googleusercontent.com\n"
        "HOMEGUARD_GMAIL__REDIRECT_URI=http://127.0.0.1:5173/api/integrations/gmail/callback\n"
        "HOMEGUARD_HOME_ASSISTANT__BASE_URL=http://10.0.0.5\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("HOMEGUARD_GMAIL__CLIENT_ID", raising=False)
    monkeypatch.delenv("HOMEGUARD_GMAIL__REDIRECT_URI", raising=False)
    monkeypatch.setenv("HOMEGUARD_HOME_ASSISTANT__BASE_URL", "http://192.168.64.3")
    monkeypatch.setenv("HOMEGUARD_ENV", "development")
    monkeypatch.setenv("HOMEGUARD_ENV_FILE", str(env_file))

    settings = load_settings(None)
    assert settings.gmail.oauth_configured is True
    assert settings.gmail.client_id == "dotenv-client-id.apps.googleusercontent.com"
    assert settings.gmail.redirect_uri == "http://127.0.0.1:5173/api/integrations/gmail/callback"
    # Explicit OS environment variable always wins over .env
    assert settings.home_assistant.base_url == "http://192.168.64.3"

    # Under TEST mode, .env is intentionally skipped for test isolation
    monkeypatch.delenv("HOMEGUARD_GMAIL__CLIENT_ID", raising=False)
    monkeypatch.setenv("HOMEGUARD_ENV", "test")
    test_settings = load_settings(None)
    assert test_settings.gmail.oauth_configured is False

