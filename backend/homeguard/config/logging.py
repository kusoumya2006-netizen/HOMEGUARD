"""Structured local logging with root hardening, typed diagnostics, and fail-closed redaction.

Logging Security & Privacy Contract (Phase 1):
- Safe logging contract: All application and future child-interaction modules
  MUST emit telemetry exclusively via ``log_diagnostic()`` with predefined event
  identifiers (``DIAGNOSTIC_EVENTS``) and strictly typed ``DIAGNOSTIC_FIELD_ALLOWLIST``
  fields (plus enum ``outcome`` / typed ``error_code`` values) or constant static
  event identifiers.
- Child transcript privacy rule: Raw speech, child utterances, ASR transcripts,
  LLM prompts containing child speech, and audio payloads MUST NEVER be passed
  as logging arguments (including formatted strings, ``extra``, or exception
  messages). Regex sanitization is defense-in-depth only, not a privacy
  guarantee; arbitrary natural-language speech cannot be detected automatically.
- Root logger policy: ``configure_logging()`` clears duplicate or unfiltered
  handlers on the root logger, upgrades it with ``_HomeguardRootLogger``, and
  installs logger-level ``SensitiveDataFilter`` plus a single sanitized JSON
  handler (``create_sanitized_handler()``). Standard third-party loggers with
  ``propagate=True`` route to that hardened root handler.
- Managed application & framework loggers: ``homeguard``, ``uvicorn``,
  ``uvicorn.error``, ``uvicorn.asgi``, ``fastapi``, and ``starlette`` are
  upgraded with ``_HomeguardLogger`` and configured with ``propagate=False``,
  logger-level ``SensitiveDataFilter``, and a ``_SanitizedHandlerList``-guarded
  single sanitized JSON handler. ``uvicorn.access`` is disabled.
- Post-startup handler mutation behavior on managed/root loggers: Handlers
  added via ``addHandler()``, ``handlers.append()``, ``handlers.insert(0, ...)``,
  slice/index replacement (``handlers[0] = ...``), or list assignment
  (``handlers = [...]``) are automatically attached to ``SensitiveDataFilter``
  via ``_SanitizedHandlerList`` / ``_HomeguardLogger``, so every handler on a
  managed logger sanitizes direct and propagated child records independently,
  regardless of ordering. Removing/clearing handlers leaves ``propagate=False``
  in place (failing silent rather than falling back to another logger).
- Third-party logger contract: Pre-existing library loggers with handlers are
  hardened at configuration time via ``protect_existing_loggers()``. External
  libraries registered after startup should use ``attach_sanitized_handler()``
  or leave ``propagate=True`` without custom unfiltered handlers.
- Explicit boundaries outside protection:
  1. Direct ``print()``, ``sys.stdout.write()``, ``sys.stderr.write()``, C/native
     library writes, and separate OS subprocesses are outside Python logging.
  2. External loggers configured *after* ``configure_logging()`` with
     ``propagate=False`` and unfiltered handlers (or custom ``Logger`` subclasses)
     bypass sanitization until ``protect_existing_loggers()`` or
     ``attach_sanitized_handler()`` is called.
  3. Unlabeled natural-language speech passed into raw ``logger.*()`` calls or
     exception messages cannot be reliably distinguished from ordinary log text
     by post-hoc filters.
"""

from __future__ import annotations

import array
import dataclasses
import ipaddress
import json
import logging
import math
import re
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time
from enum import Enum, StrEnum
from types import TracebackType
from typing import Any, Self, SupportsIndex
from uuid import UUID

from pydantic import BaseModel, SecretBytes, SecretStr

from homeguard.domain.enums import (
    ArrivalStatus,
    EnvironmentMode,
    FsmState,
    MicState,
    RecoveryGateState,
    VerificationStatus,
)

REDACTED = "[REDACTED]"
REDACTED_BINARY = "[REDACTED_BINARY]"
REDACTED_CYCLE = "[REDACTED_CYCLE]"
REDACTED_DEPTH_LIMIT = "[REDACTED_DEPTH_LIMIT]"
REDACTED_NON_ALLOWLISTED = "[REDACTED_NON_ALLOWLISTED]"
REDACTED_INVALID_VALUE = "[REDACTED_INVALID_VALUE]"
INVALID_DIAGNOSTIC_EVENT = "invalid_diagnostic_event"

_MAX_SANITIZATION_DEPTH = 16
_MAX_EXCEPTION_CHAIN_DEPTH = 5

MANAGED_LOGGERS: tuple[str, ...] = (
    "homeguard",
    "uvicorn",
    "uvicorn.error",
    "uvicorn.asgi",
    "fastapi",
    "starlette",
)
DISABLED_LOGGERS: tuple[str, ...] = ("uvicorn.access",)


class DiagnosticOutcome(StrEnum):
    """Explicit outcome identifiers allowed in diagnostic telemetry."""

    OK = "ok"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    SKIPPED = "skipped"
    TIMEOUT = "timeout"
    DEFERRED = "deferred"
    BLOCKED = "blocked"
    ESCALATED = "escalated"
    PAUSED = "paused"
    RESUMED = "resumed"
    CLEARED = "cleared"
    DEGRADED = "degraded"
    RECOVERED = "recovered"


DIAGNOSTIC_EVENTS: frozenset[str] = frozenset(
    {
        "app_startup",
        "app_shutdown",
        "button_event_received",
        "config_error",
        "config_loaded",
        "db_backup_exported",
        "db_backup_prune",
        "db_backup_quarantined",
        "db_backup_verified",
        "db_initialized",
        "db_key_rotated",
        "db_migration_applied",
        "db_privacy_cleanup",
        "db_privacy_scrub",
        "db_restore_executed",
        "db_restore_recovered",
        "db_storage_monitor",
        "db_storage_probe",
        "dek_rotation_failed",
        "dek_rotation_recovered",
        "door_adapter_offline",
        "door_adapter_reconnected",
        "door_event_processed",
        "health_check",
        "http_request",
        "readiness_check",
        "recovery_gate_checked",
        "security_audit",
        "session_state_changed",
        "speech_turn_processed",
        "step_evaluated",
        "unhandled_error",
        "uvicorn_launch",
    }
)

DIAGNOSTIC_FIELD_ALLOWLIST: frozenset[str] = frozenset(
    {
        "arrival_status",
        "backup_id",
        "bind_host",
        "correlation_id",
        "database_ready",
        "duration_ms",
        "environment",
        "error_code",
        "event",
        "fsm_state",
        "key_version",
        "lan_exposure_allowed",
        "latency_ms",
        "metadata_version",
        "method",
        "mic_state",
        "outcome",
        "path",
        "phase",
        "port",
        "pruned_count",
        "quarantined_count",
        "recovery_gate_state",
        "reminder_count",
        "retained_count",
        "schema_version",
        "scrubbed_rows",
        "session_id",
        "status_code",
        "step_id",
        "verification_status",
    }
)

_SENSITIVE_EXACT_KEYS: frozenset[str] = frozenset({"prompt", "prompts"})

# Exact segment matches after splitting key names on non-alphanumeric delimiters.
_SENSITIVE_KEY_SEGMENTS: frozenset[str] = frozenset(
    {
        "audio",
        "auth",
        "bearer",
        "body",
        "cipher",
        "dek",
        "flac",
        "header",
        "headers",
        "jwt",
        "kek",
        "key",
        "keys",
        "mp3",
        "opus",
        "pcm",
        "pin",
        "pwd",
        "query",
        "recording",
        "samples",
        "wav",
    }
)

# Substring matches for unambiguous sensitive identifiers.
_SENSITIVE_KEY_SUBSTRINGS: tuple[str, ...] = (
    "password",
    "passwd",
    "passphrase",
    "argon2",
    "secret",
    "token",
    "api_key",
    "apikey",
    "db_key",
    "dev_db_key",
    "encryption_key",
    "master_key",
    "private_key",
    "backup_key",
    "totp",
    "passcode",
    "credential",
    "authorization",
    "cookie",
    "transcript",
    "utterance",
    "child_speech",
    "child_utterance",
    "speech_text",
    "speech_input",
    "asr_text",
    "llm_prompt",
    "user_prompt",
    "system_prompt",
    "prompt_text",
    "raw_audio",
    "audio_bytes",
    "audio_chunk",
    "audio_data",
    "audio_frame",
    "mic_buffer",
    "query_params",
    "query_string",
    "request_body",
)

_SAFE_KEY_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "key_version",
        "old_key_version",
        "new_key_version",
        "backup_key_version",
        "old_key_fp_sha256",
        "new_key_fp_sha256",
        "transition_idempotency_key",
        "idempotency_key",
        "completion_idempotency_key",
    }
)

_SENSITIVE_FORMAT_PREFIX_RE = re.compile(
    r"(?ix)(?:\b(?:password|passwd|pwd|passphrase|argon2|secret|token|jwt|api_key|apikey|"
    r"dek|kek|key|db_key|dev_db_key|encryption_key|master_key|private_key|backup_key|"
    r"totp|pin|passcode|credential|authorization|cookie|transcript|utterance|"
    r"child_speech|child_utterance|speech_text|speech_input|asr_text|llm_prompt|"
    r"user_prompt|system_prompt|prompt_text|prompt|raw_audio|audio_bytes|audio_chunk|"
    r"audio_data|pcm|wav|base64|body|request_body|headers|query_params|query_string)\b\s*[=:]\s*|"
    r"\b(?:transcript|utterance|child_speech|child_utterance|speech_text|asr_text|"
    r"llm_prompt|user_prompt|system_prompt|password|passphrase|secret|token|dek|kek|"
    r"dev_db_key)\s+|"
    r"\bauthorization\s*[=:]\s*(?:bearer|basic|digest|hmac|token)\s+|"
    r"\b(?:bearer|basic)\s+)$"
)

_INLINE_AUTH_RE = re.compile(
    r"""(?ix)(?:"""
    r"""["']?(?:proxy-)?authorization["']?\s*[=:]\s*"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|"""
    r"""(?:bearer|basic|digest|hmac|token|aws4-hmac-sha256)\s+[^\s,}\];]+|[^\s,}\];]+)|"""
    r"""\bbearer\s+[^\s"',;}\]]+|"""
    r"""\bbasic\s+[A-Za-z0-9+/=._~-]{8,}"""
    r""")"""
)

_INLINE_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b"
)

_INLINE_SQLCIPHER_KEY_RE = re.compile(
    r"""(?ixs)"""
    r"""(?:\bPRAGMA\b(?:\s+|/\*.*?\*/|--[^\r\n]*\r?\n)*"""
    r"""(?:[A-Za-z_][A-Za-z0-9_]*\.)?"""
    r"""(?:re)?key(?:\s+|/\*.*?\*/|--[^\r\n]*\r?\n)*=\s*"""
    r"""(?:x?"(?:\\.|[^"\\])*"|x?'(?:\\.|[^'\\])*'|"""
    r"""x"(?:\\.|[^"\\])*"|x'(?:\\.|[^'\\])*'|[^\s;]+)"""
    r"""|\bx'[0-9a-f]{32,}'|\bx"[0-9a-f]{32,}")"""
)

_INLINE_BASE64_RE = re.compile(
    r"(?:\b(?i:base64|audio|pcm|wav|flac|opus|samples|frame|chunk|recording|payload|"
    r"buffer)\b\s*[=:]\s*[A-Za-z0-9+/=_-]{16,}|"
    r"(?:(?<=^)|(?<=[\s=:\"'\[{,;]))"
    r"(?=[A-Za-z0-9+/]{0,4096}[A-Z+/=])[A-Za-z0-9+/]{40,}={0,2}"
    r"(?=$|[\s\"'\]}),;]))"
)

_INLINE_KV_RE = re.compile(
    r"""(?ix)["']?\b(?:"""
    r"""password|passwd|pwd|passphrase|argon2|secret|token|jwt|api_key|apikey|"""
    r"""dek|kek|key|db_key|dev_db_key|encryption_key|master_key|private_key|backup_key|"""
    r"""totp|pin|passcode|credential|cookie|set-cookie|raw_audio|audio_bytes|"""
    r"""audio_chunk|audio_data|pcm|wav|body|request_body|headers|query_params|query_string"""
    r""")\b["']?\s*[=:]\s*"""
    r"""(?:\[REDACTED(?:_[A-Z0-9]+)?\]|x?"(?:\\.|[^"\\])*"|x?'(?:\\.|[^'\\])*'|"""
    r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,}\];&]+)"""
)

_INLINE_BINARY_REPR_RE = re.compile(
    r"""(?<![A-Za-z0-9_])b(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
)

_INLINE_SPEECH_RE = re.compile(
    r"""(?ix)["']?\b(?:transcript|utterance|child_speech|child_utterance|speech_text|"""
    r"""speech_input|asr_text|llm_prompt|user_prompt|system_prompt|prompt_text|prompt)\b"""
    r"""["']?\s*[=:]\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\r\n]+)"""
)

_URL_QUERY_RE = re.compile(r"\?[A-Za-z0-9_.-]+=[^\s#\"']*")

_PRINTF_SPEC_RE = re.compile(
    r"%(?:\((?P<key>[^)]+)\))?[#0\- +]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsa%]"
)

_STANDARD_RECORD_ATTRS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
        "extra_fields",
        "homeguard_error",
    }
)


def _fail_closed_placeholder(value: Any) -> str:
    return f"[REDACTED_OBJECT:{type(value).__name__}]"


def _is_already_redacted(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    return (
        value
        in (
            REDACTED,
            REDACTED_BINARY,
            REDACTED_CYCLE,
            REDACTED_DEPTH_LIMIT,
            REDACTED_NON_ALLOWLISTED,
            REDACTED_INVALID_VALUE,
        )
        or (value.startswith("[REDACTED_OBJECT:") and value.endswith("]"))
    )


def _is_binary_like(value: Any) -> bool:
    if isinstance(value, bytes | bytearray | memoryview | array.array):
        return True
    if isinstance(value, str):
        return False
    if hasattr(value, "__array_interface__"):
        return True
    if hasattr(value, "tobytes") and hasattr(value, "dtype"):
        return True
    return hasattr(value, "__buffer__")


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in _SAFE_KEY_METADATA_FIELDS:
        return False
    if lowered in _SENSITIVE_EXACT_KEYS:
        return True
    if any(token in lowered for token in _SENSITIVE_KEY_SUBSTRINGS):
        return True
    segments = [seg for seg in re.split(r"[^a-z0-9]+", lowered) if seg]
    return any(seg in _SENSITIVE_KEY_SEGMENTS for seg in segments)


def _sanitize_string(value: str) -> str:
    if _is_already_redacted(value):
        return value
    cleaned = _INLINE_AUTH_RE.sub(REDACTED, value)
    cleaned = _INLINE_JWT_RE.sub(REDACTED, cleaned)
    cleaned = _INLINE_SQLCIPHER_KEY_RE.sub(REDACTED, cleaned)
    cleaned = _INLINE_BASE64_RE.sub(REDACTED_BINARY, cleaned)
    cleaned = _INLINE_KV_RE.sub(REDACTED, cleaned)
    cleaned = _INLINE_SPEECH_RE.sub(REDACTED, cleaned)
    cleaned = _INLINE_BINARY_REPR_RE.sub(REDACTED_BINARY, cleaned)
    cleaned = _URL_QUERY_RE.sub("?[REDACTED_QUERY]", cleaned)
    return cleaned


def _sanitize_mapping_key(key: Any) -> tuple[str, bool]:
    """Sanitize dictionary keys safely; returns ``(safe_key, was_masked)``."""
    if _is_binary_like(key):
        return REDACTED_BINARY, True
    if isinstance(key, SecretStr):
        return REDACTED, True
    if isinstance(key, SecretBytes):
        return REDACTED_BINARY, True
    if isinstance(key, Enum):
        return _sanitize_mapping_key(key.value)
    if isinstance(key, str):
        sanitized = _sanitize_string(key)
        return sanitized, sanitized != key
    if key is None or isinstance(key, bool | int | float | UUID):
        return str(key), False
    return _fail_closed_placeholder(key), True


def _fail_closed_json_default(value: Any) -> str:
    """JSON fallback that never uses unrestricted ``str()`` or ``repr()``."""
    if _is_binary_like(value):
        return REDACTED_BINARY
    if isinstance(value, SecretStr):
        return REDACTED
    if isinstance(value, SecretBytes):
        return REDACTED_BINARY
    return _fail_closed_placeholder(value)


def _safe_json_dumps(payload: Any) -> str:
    return json_dumps_strict(payload)


def json_dumps_strict(payload: Any) -> str:
    """Serialize sanitized payloads to single-line ASCII JSON, failing closed on unknowns."""
    return json.dumps(
        payload,
        default=_fail_closed_json_default,
        ensure_ascii=True,
        allow_nan=False,
    )


def sanitize_value(
    value: Any,
    key_hint: str | None = None,
    *,
    _depth: int = 0,
    _active_ids: set[int] | None = None,
) -> Any:
    """Recursively sanitize mappings, collections, dataclasses, models, binary data, and strings."""
    if _depth > _MAX_SANITIZATION_DEPTH:
        return REDACTED_DEPTH_LIMIT
    if _is_already_redacted(value):
        return value
    if _is_binary_like(value):
        return REDACTED_BINARY
    if isinstance(value, SecretStr):
        return REDACTED
    if isinstance(value, SecretBytes):
        return REDACTED_BINARY
    if key_hint is not None and _is_sensitive_key(key_hint):
        return REDACTED

    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Enum):
        return sanitize_value(
            value.value,
            key_hint=key_hint,
            _depth=_depth + 1,
            _active_ids=_active_ids,
        )
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str):
        return _sanitize_string(value)

    seen = _active_ids if _active_ids is not None else set()

    if isinstance(value, Mapping):
        obj_id = id(value)
        if obj_id in seen:
            return REDACTED_CYCLE
        seen.add(obj_id)
        try:
            sanitized_map: dict[str, Any] = {}
            for raw_k, raw_v in value.items():
                safe_k, key_masked = _sanitize_mapping_key(raw_k)
                hint = raw_k if isinstance(raw_k, str) and not key_masked else safe_k
                sanitized_map[safe_k] = sanitize_value(
                    raw_v,
                    key_hint=hint,
                    _depth=_depth + 1,
                    _active_ids=seen,
                )
            return sanitized_map
        finally:
            seen.discard(obj_id)

    if isinstance(value, list | tuple | set | frozenset | deque) or (
        isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray)
    ):
        obj_id = id(value)
        if obj_id in seen:
            return REDACTED_CYCLE
        seen.add(obj_id)
        try:
            return [
                sanitize_value(item, _depth=_depth + 1, _active_ids=seen)
                for item in value
            ]
        finally:
            seen.discard(obj_id)

    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        obj_id = id(value)
        if obj_id in seen:
            return REDACTED_CYCLE
        seen.add(obj_id)
        try:
            dc_payload: dict[str, Any] = {"__type__": type(value).__name__}
            for field in dataclasses.fields(value):
                try:
                    field_val = getattr(value, field.name)
                except Exception:
                    dc_payload[field.name] = REDACTED
                else:
                    dc_payload[field.name] = sanitize_value(
                        field_val,
                        key_hint=field.name,
                        _depth=_depth + 1,
                        _active_ids=seen,
                    )
            return dc_payload
        finally:
            seen.discard(obj_id)

    if isinstance(value, BaseModel):
        obj_id = id(value)
        if obj_id in seen:
            return REDACTED_CYCLE
        seen.add(obj_id)
        try:
            model_payload: dict[str, Any] = {"__type__": type(value).__name__}
            for field_name, field_info in type(value).model_fields.items():
                if field_info.exclude:
                    model_payload[field_name] = REDACTED
                    continue
                try:
                    field_val = getattr(value, field_name)
                except Exception:
                    model_payload[field_name] = REDACTED
                else:
                    model_payload[field_name] = sanitize_value(
                        field_val,
                        key_hint=field_name,
                        _depth=_depth + 1,
                        _active_ids=seen,
                    )
            return model_payload
        finally:
            seen.discard(obj_id)

    return _fail_closed_placeholder(value)


def _summarize_exception(
    exc: BaseException,
    *,
    _depth: int = 0,
    _seen: set[int] | None = None,
) -> dict[str, Any]:
    """Build a traceback-free, sanitized error summary including cause chains."""
    visited = _seen if _seen is not None else set()
    visited.add(id(exc))

    try:
        raw_detail = str(exc)
    except Exception:
        detail = "[REDACTED_ERROR_MESSAGE]"
    else:
        detail = _sanitize_string(raw_detail)

    summary: dict[str, Any] = {
        "type": type(exc).__name__,
        "detail": detail,
    }

    if _depth >= _MAX_EXCEPTION_CHAIN_DEPTH:
        return summary

    next_exc: BaseException | None = exc.__cause__
    if next_exc is None and not exc.__suppress_context__:
        next_exc = exc.__context__

    if next_exc is not None and id(next_exc) not in visited:
        summary["cause"] = _summarize_exception(
            next_exc,
            _depth=_depth + 1,
            _seen=visited,
        )

    return summary


def _redact_args_by_template(template: str, args: Any) -> Any:
    """Redact positional or named printf arguments preceded by sensitive prefixes."""
    pos_index = 0
    positional = list(args) if isinstance(args, tuple) else None
    mapping = dict(args) if isinstance(args, Mapping) else None

    for match in _PRINTF_SPEC_RE.finditer(template):
        spec = match.group(0)
        if spec == "%%":
            continue
        prefix = template[: match.start()]
        is_sensitive_slot = bool(_SENSITIVE_FORMAT_PREFIX_RE.search(prefix))
        named_key = match.group("key")

        if named_key is not None and mapping is not None and named_key in mapping:
            if is_sensitive_slot or _is_sensitive_key(named_key):
                mapping[named_key] = REDACTED
        elif positional is not None and pos_index < len(positional):
            if is_sensitive_slot:
                arg_val = positional[pos_index]
                positional[pos_index] = REDACTED_BINARY if _is_binary_like(arg_val) else REDACTED
            pos_index += 1

    if mapping is not None:
        return mapping
    if positional is not None:
        return tuple(positional)
    return args


def _format_sanitized_args(template: str, args: Any) -> str:
    """Sanitize printf args, format safely, and drop args on formatting errors."""
    if isinstance(args, Mapping):
        sanitized_args: Any = sanitize_value(args)
    elif isinstance(args, tuple):
        sanitized_args = tuple(sanitize_value(item) for item in args)
    else:
        sanitized_args = sanitize_value(args)

    sanitized_args = _redact_args_by_template(template, sanitized_args)
    try:
        formatted = template % sanitized_args
    except (TypeError, ValueError, KeyError):
        return f"{_sanitize_string(template)} [LOG_FORMAT_ERROR_ARGS_DROPPED]"
    return _sanitize_string(formatted)


class SensitiveDataFilter(logging.Filter):
    """Logging filter that strips secrets, audio buffers, objects, and raw tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        raw_msg = record.msg
        raw_args = record.args

        if isinstance(raw_msg, str):
            if raw_args:
                record.msg = _format_sanitized_args(raw_msg, raw_args)
                record.args = None
            else:
                record.msg = _sanitize_string(raw_msg)
        else:
            sanitized_obj = sanitize_value(raw_msg)
            if isinstance(sanitized_obj, str):
                record.msg = sanitized_obj
            else:
                record.msg = _safe_json_dumps(sanitized_obj)
            record.args = None

        if record.exc_info and record.exc_info[1] is not None:
            record.homeguard_error = _summarize_exception(record.exc_info[1])
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None

        extra_fields = getattr(record, "extra_fields", None)
        if extra_fields is not None:
            record.extra_fields = sanitize_value(extra_fields)

        for attr_name in list(record.__dict__.keys()):
            if attr_name in _STANDARD_RECORD_ATTRS:
                continue
            attr_val = record.__dict__[attr_name]
            record.__dict__[attr_name] = sanitize_value(attr_val, key_hint=attr_name)

        return True


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with fail-closed sanitization."""

    def format(self, record: logging.LogRecord) -> str:
        if isinstance(record.msg, str):
            if record.args:
                message_text = _format_sanitized_args(record.msg, record.args)
            else:
                message_text = _sanitize_string(record.msg)
        else:
            sanitized_msg = sanitize_value(record.msg)
            message_text = (
                sanitized_msg if isinstance(sanitized_msg, str) else _safe_json_dumps(sanitized_msg)
            )

        payload: dict[str, Any] = {
            "timestamp_utc": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": message_text,
        }

        fields: dict[str, Any] = {}
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, Mapping):
            sanitized_extra = sanitize_value(extra_fields)
            if isinstance(sanitized_extra, dict):
                fields.update(sanitized_extra)
        elif extra_fields is not None:
            fields["extra_fields"] = sanitize_value(extra_fields)

        for attr_name, attr_val in record.__dict__.items():
            if attr_name in _STANDARD_RECORD_ATTRS:
                continue
            fields[attr_name] = sanitize_value(attr_val, key_hint=attr_name)

        if fields:
            payload["fields"] = fields

        homeguard_error = getattr(record, "homeguard_error", None)
        if isinstance(homeguard_error, dict):
            payload["error"] = sanitize_value(homeguard_error)
        elif record.exc_info and record.exc_info[1] is not None:
            payload["error"] = _summarize_exception(record.exc_info[1])

        return _safe_json_dumps(payload)


_PHASE_RE = re.compile(r"^phase-[0-8]$")
_HTTP_METHODS: frozenset[str] = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
)
_SAFE_PATH_RE = re.compile(r"^/(?:[A-Za-z0-9_-]{1,32}(?:/[A-Za-z0-9_-]{1,32})*)?$")
_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")
_UUID_STR_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_TYPED_ID_RE = re.compile(r"^(?:sess|step|req|corr|evt|task|usr)-[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_BACKUP_ID_RE = re.compile(r"^(?:hg|bak)-[A-Za-z0-9][A-Za-z0-9_-]{0,44}$")


def validate_diagnostic_event(event: Any) -> str:
    """Validate that a diagnostic event is a predefined identifier."""
    if isinstance(event, str) and event in DIAGNOSTIC_EVENTS:
        return event
    return INVALID_DIAGNOSTIC_EVENT


def _validate_bool_field(value: Any) -> Any:
    return value if isinstance(value, bool) else REDACTED_INVALID_VALUE


def _validate_int_range(min_val: int, max_val: int) -> Callable[[Any], Any]:
    def _validator(value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            return REDACTED_INVALID_VALUE
        return value if min_val <= value <= max_val else REDACTED_INVALID_VALUE

    return _validator


def _validate_non_negative_ms(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return REDACTED_INVALID_VALUE
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0 or numeric > 3_600_000.0:
        return REDACTED_INVALID_VALUE
    return value


def _validate_enum_field(enum_cls: type[StrEnum]) -> Callable[[Any], Any]:
    allowed = {member.value for member in enum_cls}

    def _validator(value: Any) -> Any:
        if isinstance(value, enum_cls):
            return value.value
        if isinstance(value, str) and value in allowed:
            return value
        return REDACTED_INVALID_VALUE

    return _validator


def _validate_phase_field(value: Any) -> Any:
    if isinstance(value, str) and len(value) <= 16 and _PHASE_RE.match(value):
        return value
    return REDACTED_INVALID_VALUE


def _validate_bind_host_field(value: Any) -> Any:
    if (
        not isinstance(value, str)
        or not (1 <= len(value) <= 64)
        or any(ch.isspace() for ch in value)
    ):
        return REDACTED_INVALID_VALUE
    if value == "localhost":
        return value
    try:
        ip_obj = ipaddress.ip_address(value)
    except ValueError:
        return REDACTED_INVALID_VALUE
    return value if ip_obj.is_loopback else REDACTED_INVALID_VALUE


def _validate_method_field(value: Any) -> Any:
    if isinstance(value, str) and value in _HTTP_METHODS:
        return value
    return REDACTED_INVALID_VALUE


def _validate_path_field(value: Any) -> Any:
    if (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and ".." not in value
        and _SAFE_PATH_RE.match(value)
    ):
        return value
    return REDACTED_INVALID_VALUE


def _validate_error_code_field(value: Any) -> Any:
    if isinstance(value, str) and 3 <= len(value) <= 48 and _ERROR_CODE_RE.match(value):
        return value
    return REDACTED_INVALID_VALUE


def _validate_identifier_field(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if not isinstance(value, str) or len(value) > 48:
        return REDACTED_INVALID_VALUE
    if _UUID_STR_RE.match(value) or _TYPED_ID_RE.match(value):
        return value
    return REDACTED_INVALID_VALUE


def _validate_backup_id_field(value: Any) -> Any:
    if isinstance(value, str) and len(value) <= 48 and _BACKUP_ID_RE.match(value):
        return value
    return REDACTED_INVALID_VALUE


_DIAGNOSTIC_FIELD_VALIDATORS: dict[str, Callable[[Any], Any]] = {
    "arrival_status": _validate_enum_field(ArrivalStatus),
    "backup_id": _validate_backup_id_field,
    "bind_host": _validate_bind_host_field,
    "correlation_id": _validate_identifier_field,
    "database_ready": _validate_bool_field,
    "duration_ms": _validate_non_negative_ms,
    "environment": _validate_enum_field(EnvironmentMode),
    "error_code": _validate_error_code_field,
    "event": validate_diagnostic_event,
    "fsm_state": _validate_enum_field(FsmState),
    "key_version": _validate_int_range(1, 100_000),
    "lan_exposure_allowed": _validate_bool_field,
    "latency_ms": _validate_non_negative_ms,
    "metadata_version": _validate_int_range(1, 1000),
    "method": _validate_method_field,
    "mic_state": _validate_enum_field(MicState),
    "outcome": _validate_enum_field(DiagnosticOutcome),
    "path": _validate_path_field,
    "phase": _validate_phase_field,
    "port": _validate_int_range(1, 65535),
    "pruned_count": _validate_int_range(0, 100_000),
    "quarantined_count": _validate_int_range(0, 100_000),
    "recovery_gate_state": _validate_enum_field(RecoveryGateState),
    "reminder_count": _validate_int_range(0, 20),
    "retained_count": _validate_int_range(0, 100_000),
    "schema_version": _validate_int_range(0, 100_000),
    "scrubbed_rows": _validate_int_range(0, 100_000_000),
    "session_id": _validate_identifier_field,
    "status_code": _validate_int_range(100, 599),
    "step_id": _validate_identifier_field,
    "verification_status": _validate_enum_field(VerificationStatus),
}


def filter_diagnostic_fields(fields: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate diagnostic fields against per-field types, formats, bounds, and enums."""
    if not fields:
        return {}
    safe_fields: dict[str, Any] = {}
    for raw_key, raw_value in fields.items():
        safe_key, key_masked = _sanitize_mapping_key(raw_key)
        validator = _DIAGNOSTIC_FIELD_VALIDATORS.get(safe_key)
        if key_masked or validator is None:
            safe_fields[safe_key] = REDACTED_NON_ALLOWLISTED
            continue
        safe_fields[safe_key] = validator(raw_value)
    return safe_fields


def log_diagnostic(
    logger: logging.Logger,
    level: int,
    event: str,
    fields: Mapping[str, Any] | None = None,
    *,
    exc_info: (
        BaseException
        | tuple[type[BaseException], BaseException, TracebackType | None]
        | tuple[None, None, None]
        | bool
        | None
    ) = None,
) -> None:
    """Emit structured telemetry restricted to ``DIAGNOSTIC_EVENTS`` and typed field schemas."""
    safe_event = validate_diagnostic_event(event)
    extra_payload = filter_diagnostic_fields(fields)
    extra_payload.setdefault("event", safe_event)
    logger.log(
        level,
        safe_event,
        exc_info=exc_info,
        extra={"extra_fields": extra_payload},
    )


def _ensure_handler_sanitized(handler: logging.Handler) -> logging.Handler:
    if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
        handler.addFilter(SensitiveDataFilter())
    return handler


class _SanitizedHandlerList(list[logging.Handler]):
    """Handler list that ensures every appended, inserted, or replaced handler filters secrets."""

    def __init__(self, handlers: Iterable[logging.Handler] = ()) -> None:
        super().__init__()
        self.extend(handlers)

    def append(self, handler: logging.Handler) -> None:
        _ensure_handler_sanitized(handler)
        if any(id(existing) == id(handler) for existing in self):
            return
        super().append(handler)

    def insert(self, index: SupportsIndex, handler: logging.Handler) -> None:
        _ensure_handler_sanitized(handler)
        if any(id(existing) == id(handler) for existing in self):
            return
        super().insert(index, handler)

    def extend(self, handlers: Iterable[logging.Handler]) -> None:
        for handler in handlers:
            self.append(handler)

    def __iadd__(self, value: Iterable[logging.Handler], /) -> Self:  # type: ignore[misc, override]
        self.extend(value)
        return self

    def __setitem__(
        self,
        index: SupportsIndex | slice,
        value: logging.Handler | Iterable[logging.Handler],
    ) -> None:
        if isinstance(index, slice):
            if not isinstance(value, Iterable):
                raise TypeError("can only assign an iterable")
            sanitized = [_ensure_handler_sanitized(item) for item in value]
            super().__setitem__(index, sanitized)
        elif isinstance(value, logging.Handler):
            super().__setitem__(index, _ensure_handler_sanitized(value))
        else:
            raise TypeError("expected logging.Handler")


class _ManagedLoggerMixin(logging.Logger):
    """Shared handler-sanitization enforcement on add, insert, and list replacement."""

    def addHandler(self, hdlr: logging.Handler) -> None:
        _ensure_handler_sanitized(hdlr)
        super().addHandler(hdlr)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "handlers" and not isinstance(value, _SanitizedHandlerList) and isinstance(
            value, Iterable
        ):
            value = _SanitizedHandlerList(value)
        super().__setattr__(name, value)


class _HomeguardLogger(_ManagedLoggerMixin, logging.Logger):
    """Managed logger enforcing handler sanitization."""


class _HomeguardRootLogger(_ManagedLoggerMixin, logging.RootLogger):
    """Root logger enforcing handler sanitization."""


def _upgrade_managed_logger_class(logger: logging.Logger) -> None:
    if isinstance(logger, logging.RootLogger):
        if not isinstance(logger, _HomeguardRootLogger):
            logger.__class__ = _HomeguardRootLogger
    elif type(logger) is logging.Logger:
        logger.__class__ = _HomeguardLogger


def create_sanitized_handler() -> logging.StreamHandler[Any]:
    """Create a stream handler enforcing ``SensitiveDataFilter`` and JSON formatting."""
    handler: logging.StreamHandler[Any] = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())
    handler.addFilter(SensitiveDataFilter())
    return handler


def harden_logger(logger: logging.Logger) -> None:
    """Attach ``SensitiveDataFilter`` to a logger and guard all current and future handlers."""
    _upgrade_managed_logger_class(logger)
    if not any(isinstance(f, SensitiveDataFilter) for f in logger.filters):
        logger.addFilter(SensitiveDataFilter())
    logger.handlers = _SanitizedHandlerList(logger.handlers)


def protect_existing_loggers() -> int:
    """Ensure every non-disabled logger already registered has sanitized handlers."""
    protected = 0
    for logger_obj in list(logging.Logger.manager.loggerDict.values()):
        if not isinstance(logger_obj, logging.Logger):
            continue
        if logger_obj.name in DISABLED_LOGGERS or logger_obj.disabled:
            continue
        if logger_obj.handlers or logger_obj.filters or logger_obj.name.startswith("homeguard."):
            harden_logger(logger_obj)
            protected += 1
    return protected


def attach_sanitized_handler(
    logger_name: str,
    level: int | None = None,
    *,
    propagate: bool = False,
) -> logging.Logger:
    """Integration contract for external libraries needing explicit handler configuration."""
    logger = logging.getLogger(logger_name)
    _upgrade_managed_logger_class(logger)
    if level is not None:
        logger.setLevel(level)
    logger.propagate = propagate
    logger.disabled = False
    logger.handlers = _SanitizedHandlerList([create_sanitized_handler()])
    logger.filters.clear()
    logger.addFilter(SensitiveDataFilter())
    return logger


def _install_managed_logger(
    name: str,
    numeric_level: int,
    *,
    propagate: bool = False,
) -> logging.Logger:
    logger = logging.getLogger(name)
    _upgrade_managed_logger_class(logger)
    logger.setLevel(numeric_level)
    logger.propagate = propagate
    logger.disabled = False
    logger.handlers = _SanitizedHandlerList([create_sanitized_handler()])
    logger.filters.clear()
    logger.addFilter(SensitiveDataFilter())
    return logger


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configure root, ``homeguard``, and framework loggers with fail-closed sanitization."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    for disabled_name in DISABLED_LOGGERS:
        disabled_logger = logging.getLogger(disabled_name)
        disabled_logger.handlers.clear()
        disabled_logger.filters.clear()
        disabled_logger.propagate = False
        disabled_logger.disabled = True

    # Harden the root logger so propagated third-party records cannot emit unsanitized.
    _install_managed_logger("", numeric_level, propagate=False)

    primary_logger = _install_managed_logger("homeguard", numeric_level, propagate=False)
    for managed_name in MANAGED_LOGGERS:
        if managed_name != "homeguard":
            _install_managed_logger(managed_name, numeric_level, propagate=False)

    protect_existing_loggers()
    return primary_logger
