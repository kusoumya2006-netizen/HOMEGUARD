from __future__ import annotations

import array
import ast
import inspect
import io
import json
import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field, SecretStr

from homeguard.app import create_app
from homeguard.config.logging import (
    _DIAGNOSTIC_FIELD_VALIDATORS,
    DIAGNOSTIC_EVENTS,
    DIAGNOSTIC_FIELD_ALLOWLIST,
    DISABLED_LOGGERS,
    INVALID_DIAGNOSTIC_EVENT,
    MANAGED_LOGGERS,
    REDACTED,
    REDACTED_BINARY,
    REDACTED_CYCLE,
    REDACTED_DEPTH_LIMIT,
    REDACTED_INVALID_VALUE,
    REDACTED_NON_ALLOWLISTED,
    SensitiveDataFilter,
    StructuredJsonFormatter,
    attach_sanitized_handler,
    configure_logging,
    filter_diagnostic_fields,
    log_diagnostic,
    sanitize_value,
)
from homeguard.config.settings import HomeguardSettings


def _make_memory_logger(name: str) -> tuple[logging.Logger, io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SensitiveDataFilter())
    handler.setFormatter(StructuredJsonFormatter())

    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.filters.clear()
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addFilter(SensitiveDataFilter())
    logger.addHandler(handler)
    return logger, stream


@dataclass
class _DeviceSessionDataclass:
    session_id: str
    password: str
    raw_audio: bytes


class _SampleModel(BaseModel):
    step_name: str
    api_token: str
    secret_box: SecretStr
    dev_db_key_placeholder: str = Field(default="hidden-placeholder", exclude=True)


class _OpaqueSecretObject:
    def __init__(self, secret_text: str) -> None:
        self._secret_text = secret_text

    def __repr__(self) -> str:
        return f"_OpaqueSecretObject(secret={self._secret_text!r})"

    def __str__(self) -> str:
        return self._secret_text


class _FakeNumpyAudioBuffer:
    dtype = "int16"
    __array_interface__ = {"shape": (4,), "typestr": "<i2"}

    def tobytes(self) -> bytes:
        return b"\x11\x22\x33\x44"

    def __repr__(self) -> str:
        return "FakeNumpyAudio([100, -200, 300, -400])"


def test_sanitize_value_masks_sensitive_keys_binary_and_inline_tokens() -> None:
    payload = {
        "password": "my-secret-password",
        "dek": "wrapped-key-material",
        "kek": "key-encryption-key-secret",
        "transcript": "child said hello",
        "raw_audio": b"\x00\x01\x02\x03",
        "pcm_chunk": bytearray(b"abcd"),
        "nested": {
            "api_token": "tok-12345",
            "safe_count": 3,
        },
        "header_line": "Authorization: Bearer abc.def.ghi",
        "inline_kv": "token=xyz987 status=ok",
    }

    cleaned = sanitize_value(payload)
    assert cleaned["password"] == REDACTED
    assert cleaned["dek"] == REDACTED
    assert cleaned["kek"] == REDACTED
    assert cleaned["transcript"] == REDACTED
    assert cleaned["raw_audio"] == REDACTED_BINARY
    assert cleaned["pcm_chunk"] == REDACTED_BINARY
    assert cleaned["nested"]["api_token"] == REDACTED
    assert cleaned["nested"]["safe_count"] == 3
    assert "abc.def.ghi" not in cleaned["header_line"]
    assert REDACTED in cleaned["header_line"]
    assert "xyz987" not in cleaned["inline_kv"]
    assert REDACTED in cleaned["inline_kv"]


def test_dataclass_pydantic_model_and_opaque_object_never_expose_raw_secrets() -> None:
    logger, stream = _make_memory_logger("homeguard.test.objects")

    dc = _DeviceSessionDataclass(
        session_id="sess-1",
        password="dc-secret-password",
        raw_audio=b"\xde\xad\xbe\xef",
    )
    model = _SampleModel(
        step_name="wash_hands",
        api_token="model-api-token-secret",
        secret_box=SecretStr("pydantic-secret-box"),
        dev_db_key_placeholder="excluded-db-key-secret",
    )
    opaque = _OpaqueSecretObject("opaque-secret-value")

    logger.info(
        "objects",
        extra={
            "dc": dc,
            "model": model,
            "opaque": opaque,
        },
    )

    output = stream.getvalue()
    record = json.loads(output.strip())
    assert record["fields"]["dc"] == {
        "__type__": "_DeviceSessionDataclass",
        "session_id": "sess-1",
        "password": REDACTED,
        "raw_audio": REDACTED_BINARY,
    }
    assert record["fields"]["model"] == {
        "__type__": "_SampleModel",
        "step_name": "wash_hands",
        "api_token": REDACTED,
        "secret_box": REDACTED,
        "dev_db_key_placeholder": REDACTED,
    }
    assert record["fields"]["opaque"] == "[REDACTED_OBJECT:_OpaqueSecretObject]"
    for leaked in (
        "dc-secret-password",
        "model-api-token-secret",
        "pydantic-secret-box",
        "excluded-db-key-secret",
        "opaque-secret-value",
    ):
        assert leaked not in output


def test_sensitive_dictionary_keys_nested_mappings_collections_and_cycles() -> None:
    logger, stream = _make_memory_logger("homeguard.test.mappings")

    cyclic_dict: dict[str, Any] = {"step": "s1"}
    cyclic_dict["self"] = cyclic_dict

    deep: dict[str, Any] = {"leaf": "ok"}
    for _ in range(20):
        deep = {"next": deep}

    nested = MappingProxyType(
        {
            "Authorization: Bearer leaked-key-token": "val",
            "token=leaked-kv-key": "some-val",
            b"binary-key-secret": "other-val",
            _OpaqueSecretObject("key-obj-secret"): "v",
            "items": (
                MappingProxyType({"pin": "4321", "passcode": "8899"}),
                frozenset({"dev_db_key=frozen-db-key"}),
                deque(["status=ok", _OpaqueSecretObject("deque-obj-secret")]),
            ),
            "cyclic": cyclic_dict,
            "deep": deep,
        }
    )

    logger.info("collections", extra={"payload": nested})
    output = stream.getvalue()
    parsed = json.loads(output.strip())

    assert "leaked-key-token" not in output
    assert "leaked-kv-key" not in output
    assert "binary-key-secret" not in output
    assert "key-obj-secret" not in output
    assert "4321" not in output
    assert "8899" not in output
    assert "frozen-db-key" not in output
    assert "deque-obj-secret" not in output
    assert REDACTED_CYCLE in output
    assert REDACTED_DEPTH_LIMIT in output
    assert parsed["fields"]["payload"]["cyclic"]["step"] == "s1"


def test_formatted_transcript_db_key_json_passwords_multiword_and_basic_auth() -> None:
    logger, stream = _make_memory_logger("homeguard.test.strings")

    logger.info("ASR transcript=%s dev_db_key=%s", "child said I got home", "hex-dev-db-key-99")
    logger.info('JSON payload={"password": "json-secret-pass", "pin": 9876}')
    logger.info('Multiword password="my super secret phrase" transcript="child private speech"')
    logger.info("Basic Authorization: Basic dXNlcjpwYXNzMTIz")
    logger.info('JSON Auth {"Authorization": "Basic YWJjOmRlZjEyMw=="}')
    logger.info("Format Auth Authorization: Basic %s", "c3VwZXItYmFzaWM=")
    logger.info("Raw JWT eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZG1pbiJ9.sigValue123")

    output = stream.getvalue()
    lines = [json.loads(line) for line in output.strip().splitlines()]
    assert len(lines) == 7

    for leaked in (
        "child said I got home",
        "hex-dev-db-key-99",
        "json-secret-pass",
        "9876",
        "my super secret phrase",
        "child private speech",
        "dXNlcjpwYXNzMTIz",
        "YWJjOmRlZjEyMw==",
        "c3VwZXItYmFzaWM=",
        "eyJhbGciOiJIUzI1NiJ9",
    ):
        assert leaked not in output

    assert REDACTED in lines[0]["message"]
    assert REDACTED in lines[1]["message"]
    assert REDACTED in lines[2]["message"]
    assert REDACTED in lines[3]["message"]
    assert REDACTED in lines[4]["message"]
    assert REDACTED in lines[5]["message"]
    assert REDACTED in lines[6]["message"]


def test_exceptions_strip_tracebacks_sanitize_chains_and_guard_uncontrolled_handlers() -> None:
    logger, stream = _make_memory_logger("homeguard.test.exceptions")

    uncontrolled_stream = io.StringIO()
    uncontrolled_handler = logging.StreamHandler(uncontrolled_stream)
    logger.addHandler(uncontrolled_handler)

    try:
        try:
            raise ValueError('transcript="child cried loudly" {"secret": "inner-exc-secret"}')
        except ValueError as inner_exc:
            raise RuntimeError("outer failure password=outer-exc-secret") from inner_exc
    except RuntimeError:
        logger.exception("pipeline_error")

    structured_output = stream.getvalue()
    uncontrolled_output = uncontrolled_stream.getvalue()
    combined = structured_output + uncontrolled_output

    for leaked in ("child cried loudly", "inner-exc-secret", "outer-exc-secret", "Traceback"):
        assert leaked not in combined

    parsed = json.loads(structured_output.strip())
    assert parsed["error"]["type"] == "RuntimeError"
    assert REDACTED in parsed["error"]["detail"]
    assert parsed["error"]["cause"]["type"] == "ValueError"
    assert REDACTED in parsed["error"]["cause"]["detail"]


def test_memoryview_and_array_audio_data_and_byte_reprs_are_redacted() -> None:
    logger, stream = _make_memory_logger("homeguard.test.audio")

    mv = memoryview(b"secret-pcm-frame")
    arr = array.array("h", [120, -340, 512, -1024])
    fake_np = _FakeNumpyAudioBuffer()
    wav_repr = f"chunk={b'RIFFWAVDATA'!r}"

    logger.info(
        "audio",
        extra={
            "view_blob": mv,
            "pcm_samples": arr,
            "np_frame": fake_np,
            "audio_chunk": "base64-encoded-opus-frame",
            "repr_text": wav_repr,
        },
    )

    output = stream.getvalue()
    parsed = json.loads(output.strip())
    assert parsed["fields"]["view_blob"] == REDACTED_BINARY
    assert parsed["fields"]["pcm_samples"] == REDACTED_BINARY
    assert parsed["fields"]["np_frame"] == REDACTED_BINARY
    assert parsed["fields"]["audio_chunk"] == REDACTED
    assert parsed["fields"]["repr_text"] == f"chunk={REDACTED_BINARY}"
    for leaked in ("secret-pcm-frame", "-340", "1024", "RIFFWAVDATA", "base64-encoded-opus-frame"):
        assert leaked not in output


def test_http_headers_bodies_cookies_and_query_params_are_redacted() -> None:
    logger, stream = _make_memory_logger("homeguard.test.http")

    logger.info(
        "request callback url=https://127.0.0.1:8443/cb?code=oauth-secret&state=xyz",
        extra={
            "headers": {"x-custom": "hdr-secret-val"},
            "body": "raw-request-body-secret",
            "request_body": {"user": "parent", "pin": "1111"},
            "cookie": "session=cookie-secret-val",
            "query_params": {"next": "/home?secret=q1"},
        },
    )

    output = stream.getvalue()
    parsed = json.loads(output.strip())
    assert parsed["fields"]["headers"] == REDACTED
    assert parsed["fields"]["body"] == REDACTED
    assert parsed["fields"]["request_body"] == REDACTED
    assert parsed["fields"]["cookie"] == REDACTED
    assert parsed["fields"]["query_params"] == REDACTED
    assert "?[REDACTED_QUERY]" in parsed["message"]
    for leaked in (
        "oauth-secret",
        "hdr-secret-val",
        "raw-request-body-secret",
        "cookie-secret-val",
        "secret=q1",
    ):
        assert leaked not in output


def test_non_string_messages_and_format_error_never_leak_arguments() -> None:
    logger, stream = _make_memory_logger("homeguard.test.nonstring")

    logger.info(_DeviceSessionDataclass("s2", "dc-msg-secret", b"raw-pcm"))
    logger.info(_OpaqueSecretObject("opaque-msg-secret"))
    logger.info(memoryview(b"raw-view-msg"))
    logger.info("bad format %s %s", "arg-secret-should-drop")

    output = stream.getvalue()
    lines = [json.loads(line) for line in output.strip().splitlines()]
    assert len(lines) == 4

    for leaked in (
        "dc-msg-secret",
        "raw-pcm",
        "opaque-msg-secret",
        "raw-view-msg",
        "arg-secret-should-drop",
    ):
        assert leaked not in output

    assert "LOG_FORMAT_ERROR_ARGS_DROPPED" in lines[3]["message"]


def test_configure_logging_manages_framework_loggers_and_documents_boundary() -> None:
    logger = configure_logging("WARNING")
    assert logger.level == logging.WARNING
    assert len(logger.handlers) == 1
    assert any(isinstance(f, SensitiveDataFilter) for f in logger.filters)

    for name in MANAGED_LOGGERS:
        managed = logging.getLogger(name)
        assert managed.propagate is False
        assert managed.disabled is False
        assert len(managed.handlers) == 1
        assert isinstance(managed.handlers[0].formatter, StructuredJsonFormatter)
        assert any(isinstance(f, SensitiveDataFilter) for f in managed.filters)

    for name in DISABLED_LOGGERS:
        disabled = logging.getLogger(name)
        assert disabled.disabled is True
        assert disabled.propagate is False
        assert len(disabled.handlers) == 0


def test_third_party_logger_integration_and_unmanaged_boundary() -> None:
    configure_logging("INFO")

    # 1. Explicit integration contract: attach_sanitized_handler() protects third-party loggers.
    integrated_logger = attach_sanitized_handler("third_party.integrated", logging.INFO)
    integrated_stream = io.StringIO()
    handler = integrated_logger.handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(integrated_stream)
    integrated_logger.info("third-party password=integrated-secret")
    assert "integrated-secret" not in integrated_stream.getvalue()
    assert REDACTED in integrated_stream.getvalue()

    # 2. Unmanaged third-party logger created AFTER startup with propagate=False + raw handler
    # remains outside the sanitization boundary until hardened or integrated.
    unmanaged_stream = io.StringIO()
    unmanaged_handler = logging.StreamHandler(unmanaged_stream)
    unmanaged_logger = logging.getLogger("third_party.unmanaged")
    unmanaged_logger.handlers.clear()
    unmanaged_logger.filters.clear()
    unmanaged_logger.propagate = False
    unmanaged_logger.setLevel(logging.INFO)
    unmanaged_logger.addHandler(unmanaged_handler)
    unmanaged_logger.info("unmanaged password=outside-boundary-secret")
    assert "outside-boundary-secret" in unmanaged_stream.getvalue()


def test_root_logger_clears_uncontrolled_duplicates_and_sanitizes_propagated_records(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = logging.getLogger()
    stale_stream = io.StringIO()
    root.addHandler(logging.StreamHandler(stale_stream))
    root.addHandler(logging.StreamHandler(stale_stream))
    assert len(root.handlers) >= 2

    configure_logging("INFO")
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0].formatter, StructuredJsonFormatter)
    assert any(isinstance(f, SensitiveDataFilter) for f in root.filters)

    # Root direct log is sanitized.
    root.info("root check token=root-direct-secret")
    # Default third-party logger (propagate=True, no own handlers) routes to hardened root.
    ext_logger = logging.getLogger("external.default_propagating")
    ext_logger.handlers.clear()
    ext_logger.filters.clear()
    ext_logger.propagate = True
    ext_logger.setLevel(logging.INFO)
    ext_logger.info("external msg password=propagated-ext-secret")
    # Managed homeguard logger emits once (not duplicated via root).
    logging.getLogger("homeguard").info("single_homeguard_event")

    stderr_out = capsys.readouterr().err
    assert "root-direct-secret" not in stderr_out
    assert "propagated-ext-secret" not in stderr_out
    assert stale_stream.getvalue() == ""
    assert stderr_out.count('"message": "single_homeguard_event"') == 1


def test_diagnostic_field_schema_strict_validation_and_exhaustiveness() -> None:
    assert set(DIAGNOSTIC_FIELD_ALLOWLIST) == set(_DIAGNOSTIC_FIELD_VALIDATORS)

    valid_payload: dict[str, Any] = {
        "arrival_status": "CHILD_SELF_CONFIRMED",
        "backup_id": "hg-20261204T120000Z-abcdef123456",
        "bind_host": "127.0.0.1",
        "correlation_id": "req-42",
        "database_ready": False,
        "duration_ms": 12.5,
        "environment": "development",
        "error_code": "ASR_TIMEOUT",
        "event": "speech_turn_processed",
        "fsm_state": "TASK_PROMPTING",
        "key_version": 2,
        "lan_exposure_allowed": False,
        "latency_ms": 142,
        "metadata_version": 1,
        "method": "GET",
        "mic_state": "ACTIVE_LISTENING",
        "outcome": "ok",
        "path": "/readyz",
        "phase": "phase-1",
        "port": 8443,
        "pruned_count": 3,
        "quarantined_count": 1,
        "recovery_gate_state": "STORAGE_HEALTHY",
        "reminder_count": 2,
        "retained_count": 5,
        "schema_version": 2,
        "scrubbed_rows": 14,
        "session_id": UUID("550e8400-e29b-41d4-a716-446655440000"),
        "status_code": 200,
        "step_id": "step-01",
        "verification_status": "DURATION_ELAPSED",
    }
    validated = filter_diagnostic_fields(valid_payload)
    assert validated["arrival_status"] == "CHILD_SELF_CONFIRMED"
    assert validated["backup_id"] == "hg-20261204T120000Z-abcdef123456"
    assert validated["metadata_version"] == 1
    assert validated["schema_version"] == 2
    assert validated["scrubbed_rows"] == 14
    assert validated["bind_host"] == "127.0.0.1"
    assert validated["session_id"] == "550e8400-e29b-41d4-a716-446655440000"
    assert validated["outcome"] == "ok"
    assert validated["port"] == 8443

    # Every allowlisted field must reject free-form speech, nested objects, long strings, & base64.
    bad_speech = "child said mom hid the spare key"
    bad_base64 = "UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQ=="
    bad_nested = {"raw_text": bad_speech}
    long_str = "x" * 200

    for field_name in DIAGNOSTIC_FIELD_ALLOWLIST:
        expected = INVALID_DIAGNOSTIC_EVENT if field_name == "event" else REDACTED_INVALID_VALUE
        for bad_val in (bad_speech, bad_base64, bad_nested, long_str, b"raw-bytes", [bad_speech]):
            res = filter_diagnostic_fields({field_name: bad_val})
            assert res[field_name] == expected, f"{field_name} accepted {bad_val!r}"

    # Verify numeric/bool/host/path boundary rejections (e.g. bool is not a valid port).
    edge_invalid = filter_diagnostic_fields(
        {
            "port": True,
            "status_code": 999,
            "reminder_count": True,
            "duration_ms": -5.0,
            "bind_host": "0.0.0.0",
            "path": "/healthz?token=leak",
            "error_code": "freeform text",
            "method": "TRACE",
            "phase": "phase-99",
            "environment": "staging",
            "fsm_state": "UNKNOWN_STATE",
        }
    )
    for field_name, sanitized_val in edge_invalid.items():
        assert sanitized_val == REDACTED_INVALID_VALUE, f"{field_name} was not rejected"

    # Invalid diagnostic event names must fail closed without reflecting arbitrary prose.
    app_logger = configure_logging("INFO")
    mem_stream = io.StringIO()
    mem_handler = logging.StreamHandler(mem_stream)
    mem_handler.setFormatter(StructuredJsonFormatter())
    app_logger.addHandler(mem_handler)

    log_diagnostic(
        app_logger,
        logging.INFO,
        "Child said: open the front door",
        fields={
            "outcome": "child spoke freely",
            "error_code": bad_base64,
            "unlisted_prompt": "tell me a joke",
        },
    )
    logged = mem_stream.getvalue()
    parsed = json.loads(logged.strip())
    assert parsed["message"] == INVALID_DIAGNOSTIC_EVENT
    assert parsed["fields"]["event"] == INVALID_DIAGNOSTIC_EVENT
    assert parsed["fields"]["outcome"] == REDACTED_INVALID_VALUE
    assert parsed["fields"]["error_code"] == REDACTED_INVALID_VALUE
    assert parsed["fields"]["unlisted_prompt"] == REDACTED_NON_ALLOWLISTED
    for forbidden in ("open the front door", "child spoke freely", bad_base64, "tell me a joke"):
        assert forbidden not in logged


def test_child_transcript_privacy_variants_and_detection_limits(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app_logger = configure_logging("INFO")
    utterance = "my mom hid the spare key behind the flowerpot"
    prompt = f"Child said: {utterance}. Reply kindly."

    # 1. Preformatted labeled transcript string
    app_logger.info(f"preformatted transcript: {utterance}")
    # 2. Labeled f-string transcript and prompt interpolation
    app_logger.info(f"ASR transcript={utterance}")
    app_logger.info(f"LLM prompt={prompt}")
    # 3. Transcript passed via space-separated and delimited printf arguments
    app_logger.info("Transcript %s", utterance)
    app_logger.info("ASR state=active transcript=%s", utterance)
    app_logger.info("Named slot %(transcript)s", {"transcript": utterance})
    # 4. Structured transcript fields
    app_logger.info(
        "structured_speech",
        extra={
            "transcript": utterance,
            "utterance": utterance,
            "prompt": prompt,
        },
    )
    # 5. Nested child-speech fields
    app_logger.info(
        "nested_speech",
        extra={
            "asr": {
                "child_speech": utterance,
                "segments": [{"asr_text": utterance, "llm_prompt": prompt}],
            }
        },
    )
    # 6. Safe typed diagnostic emission instead of raw speech
    log_diagnostic(
        app_logger,
        logging.INFO,
        "speech_turn_processed",
        fields={
            "fsm_state": "TASK_PROMPTING",
            "latency_ms": 142,
            "outcome": "failed",
            "error_code": "ASR_TIMEOUT",
        },
    )

    protected_output = capsys.readouterr().err
    assert utterance not in protected_output
    assert "spare key" not in protected_output
    assert "flowerpot" not in protected_output
    assert "Reply kindly" not in protected_output

    lines = [json.loads(line) for line in protected_output.strip().splitlines()]
    assert len(lines) == 9
    assert lines[3]["message"] == f"Transcript {REDACTED}"
    assert lines[8]["fields"]["outcome"] == "failed"
    assert lines[8]["fields"]["error_code"] == "ASR_TIMEOUT"

    # 7. KNOWN UNPROTECTED LIMITATION (explicitly NOT safe behavior):
    # Post-hoc regex/filters CANNOT detect arbitrary unlabeled natural-language speech
    # when a caller violates policy and interpolates speech into logs or exceptions.
    app_logger.info(f"Transcript {utterance}")
    try:
        raise ValueError(f"Unlabeled failure near {utterance}")
    except ValueError:
        app_logger.exception("ASR failed: %s", utterance)

    unlabeled_output = capsys.readouterr().err
    unlabeled_lines = [json.loads(line) for line in unlabeled_output.strip().splitlines()]
    assert len(unlabeled_lines) == 2
    assert utterance in unlabeled_lines[0]["message"]
    assert utterance in unlabeled_lines[1]["message"]
    assert utterance in unlabeled_lines[1]["error"]["detail"]
    assert "Traceback" not in unlabeled_output


def test_handler_bypass_scenarios_and_documented_boundary(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Pre-existing third-party logger with unfiltered handler created BEFORE configure_logging().
    preexisting_stream = io.StringIO()
    preexisting_logger = logging.getLogger("third_party.preexisting")
    preexisting_logger.handlers.clear()
    preexisting_logger.filters.clear()
    preexisting_logger.propagate = False
    preexisting_logger.setLevel(logging.INFO)
    preexisting_logger.addHandler(logging.StreamHandler(preexisting_stream))

    app_logger = configure_logging("INFO")

    # 1. Pre-existing third-party handler was hardened by configure_logging().
    try:
        raise ValueError("preexisting password=pre-secret")
    except ValueError:
        preexisting_logger.exception("pre_err token=pre-msg-secret")
    pre_out = preexisting_stream.getvalue()
    assert "pre-secret" not in pre_out
    assert "pre-msg-secret" not in pre_out
    assert "Traceback" not in pre_out
    assert REDACTED in pre_out

    # 2. Appended unfiltered handler on homeguard sanitizes BOTH direct and child exceptions.
    extra_stream = io.StringIO()
    extra_handler = logging.StreamHandler(extra_stream)
    app_logger.addHandler(extra_handler)

    try:
        raise RuntimeError("app boom token=direct-extra-secret")
    except RuntimeError:
        app_logger.exception("direct_err password=direct-msg-secret")

    child = logging.getLogger("homeguard.sub.component")
    child.handlers.clear()
    child.filters.clear()
    child.propagate = True
    child.setLevel(logging.INFO)
    try:
        raise ValueError("child boom dev_db_key=child-exc-secret")
    except ValueError:
        child.exception("child_err token=child-msg-secret")

    extra_out = extra_stream.getvalue()
    for leaked in (
        "direct-extra-secret",
        "direct-msg-secret",
        "child-exc-secret",
        "child-msg-secret",
        "Traceback",
    ):
        assert leaked not in extra_out
    assert "child_err [REDACTED]" in extra_out

    # 3. Prepended unfiltered handler (index 0) on homeguard AFTER configure_logging()
    # MUST independently sanitize BOTH direct and propagated child records (no ordering bypass).
    prepended_stream = io.StringIO()
    app_logger.handlers.insert(0, logging.StreamHandler(prepended_stream))
    app_logger.info("direct_prepended token=prepended-direct-secret")
    child.info("child_prepended token=prepended-child-secret")
    try:
        raise RuntimeError("prepended boom password=prepended-exc-secret")
    except RuntimeError:
        child.exception("child_prepended_exc secret=prepended-exc-msg")

    prepended_out = prepended_stream.getvalue()
    for leaked in (
        "prepended-direct-secret",
        "prepended-child-secret",
        "prepended-exc-secret",
        "prepended-exc-msg",
        "Traceback",
    ):
        assert leaked not in prepended_out
    assert prepended_out.count(REDACTED) >= 3

    # 4. Replacing handlers via index assignment or full list replacement also enforces filtering.
    replaced_stream = io.StringIO()
    app_logger.handlers = [logging.StreamHandler(replaced_stream)]
    child.info("child_replaced token=replaced-child-secret")
    assert "replaced-child-secret" not in replaced_stream.getvalue()
    assert REDACTED in replaced_stream.getvalue()

    # 5. Clearing all handlers leaves propagate=False (no fallback leakage to root).
    root_stream = io.StringIO()
    root_logger = logging.getLogger("")
    root_logger.handlers.insert(0, logging.StreamHandler(root_stream))
    app_logger.handlers.clear()
    child.info("silent_after_clear token=cleared-secret")
    assert root_stream.getvalue() == ""

    # 6. Restore default handlers and check every configured handler emits sanitized JSON on errors.
    configure_logging("INFO")
    mirror_streams: dict[str, io.StringIO] = {}
    for target_name in ("", *MANAGED_LOGGERS):
        mirror = io.StringIO()
        mirror_streams[target_name] = mirror
        logging.getLogger(target_name).handlers.insert(0, logging.StreamHandler(mirror))

    for target_name in ("", *MANAGED_LOGGERS):
        try:
            raise ValueError(f"boom in {target_name or 'root'} password=handler-exc-secret")
        except ValueError:
            logging.getLogger(target_name).exception("handler_exc_check token=handler-msg-secret")

    stderr_out = capsys.readouterr().err
    for stream_name, stream_obj in mirror_streams.items():
        mirror_out = stream_obj.getvalue()
        assert "handler-exc-secret" not in mirror_out, f"leaked exc in {stream_name or 'root'}"
        assert "handler-msg-secret" not in mirror_out, f"leaked msg in {stream_name or 'root'}"
        assert "Traceback" not in mirror_out, f"traceback leaked in {stream_name or 'root'}"
        assert REDACTED in mirror_out

    for leaked in ("handler-exc-secret", "handler-msg-secret", "Traceback"):
        assert leaked not in stderr_out


_LOGGER_METHOD_NAMES: frozenset[str] = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
)
_APPROVED_DIRECT_LOGGER_CALLSITE_FILES: frozenset[str] = frozenset(
    {"backend/homeguard/config/logging.py"}
)
_FORBIDDEN_SPEECH_AUDIO_TOKENS: tuple[str, ...] = (
    "transcript",
    "utterance",
    "child_speech",
    "child_utterance",
    "speech_text",
    "asr_text",
    "asr_output",
    "spoken_text",
    "raw_audio",
    "audio_bytes",
    "audio_chunk",
    "audio_data",
    "audio_frame",
    "pcm_bytes",
    "pcm_frame",
    "wav_bytes",
    "llm_prompt",
    "user_prompt",
    "system_prompt",
    "spoken_prompt",
)


def _node_identifier_names(node: ast.AST) -> list[str]:
    names: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.append(child.id.lower())
        elif isinstance(child, ast.Attribute):
            names.append(child.attr.lower())
    return names


def _contains_forbidden_speech_var(node: ast.AST) -> str | None:
    for ident in _node_identifier_names(node):
        for token in _FORBIDDEN_SPEECH_AUDIO_TOKENS:
            if token in ident:
                return ident
    return None


def _is_dynamic_format_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
    )


def _extract_kwarg(node: ast.Call, name: str) -> ast.AST | None:
    for kw in node.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _find_unsafe_logging_patterns(source: str, filename: str) -> list[str]:
    """Static AST guard enforcing log_diagnostic() and blocking unsafe logging/stdio."""
    tree = ast.parse(source, filename=filename)
    findings: list[str] = []
    is_logging_impl = filename in _APPROVED_DIRECT_LOGGER_CALLSITE_FILES

    # Map every node to its enclosing function name so only log_diagnostic may call logger.log.
    parent_fn: dict[int, str] = {}
    for top in ast.walk(tree):
        if isinstance(top, ast.FunctionDef | ast.AsyncFunctionDef):
            for child in ast.walk(top):
                parent_fn[id(child)] = top.name

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in {"stdout", "stderr"}:
            findings.append(f"{filename}:{node.lineno}: direct sys.{node.attr} reference")

        if isinstance(node, ast.Raise) and node.exc is not None:
            bad_ident = _contains_forbidden_speech_var(node.exc)
            if bad_ident is not None:
                findings.append(
                    f"{filename}:{node.lineno}: exception constructed from sensitive var "
                    f"'{bad_ident}'"
                )

        if not isinstance(node, ast.Call):
            continue

        if isinstance(node.func, ast.Name) and node.func.id == "print":
            findings.append(f"{filename}:{node.lineno}: direct print() call in application code")
            continue

        is_direct_logger_call = (
            isinstance(node.func, ast.Attribute) and node.func.attr in _LOGGER_METHOD_NAMES
        )
        is_diagnostic_call = isinstance(node.func, ast.Name) and node.func.id == "log_diagnostic"

        if is_direct_logger_call and isinstance(node.func, ast.Attribute):
            enclosing = parent_fn.get(id(node), "")
            if not (is_logging_impl and enclosing == "log_diagnostic" and node.func.attr == "log"):
                findings.append(
                    f"{filename}:{node.lineno}: direct logger.{node.func.attr}() call "
                    "bypasses log_diagnostic()"
                )
            continue

        if not is_diagnostic_call:
            continue

        for subnode in [*node.args, *(kw.value for kw in node.keywords)]:
            if any(isinstance(child, ast.JoinedStr) for child in ast.walk(subnode)):
                findings.append(f"{filename}:{node.lineno}: f-string passed to log_diagnostic()")
                break

        event_node = node.args[2] if len(node.args) > 2 else _extract_kwarg(node, "event")
        if event_node is None:
            findings.append(f"{filename}:{node.lineno}: missing event argument in log_diagnostic()")
        elif _is_dynamic_format_expr(event_node):
            findings.append(
                f"{filename}:{node.lineno}: dynamic string formatting in log_diagnostic event"
            )
        elif not (
            isinstance(event_node, ast.Constant)
            and isinstance(event_node.value, str)
            and event_node.value in DIAGNOSTIC_EVENTS
        ):
            findings.append(
                f"{filename}:{node.lineno}: event must be a static literal in DIAGNOSTIC_EVENTS"
            )

        fields_node = node.args[3] if len(node.args) > 3 else _extract_kwarg(node, "fields")
        if isinstance(fields_node, ast.Dict):
            for key_node in fields_node.keys:
                if (
                    key_node is None
                    or not isinstance(key_node, ast.Constant)
                    or not isinstance(key_node.value, str)
                    or key_node.value not in DIAGNOSTIC_FIELD_ALLOWLIST
                ):
                    findings.append(
                        f"{filename}:{node.lineno}: unallowlisted diagnostic field key"
                    )
                    break

        for subnode in [*node.args, *(kw.value for kw in node.keywords)]:
            bad_ident = _contains_forbidden_speech_var(subnode)
            if bad_ident is not None:
                findings.append(
                    f"{filename}:{node.lineno}: forbidden speech/audio variable "
                    f"'{bad_ident}' in logging call"
                )
                break

    return findings


def test_static_logging_privacy_guard_across_application_modules() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    target_dirs = [repo_root / "backend" / "homeguard", repo_root / "speech_worker"]
    all_findings: list[str] = []

    for root_dir in target_dirs:
        if not root_dir.exists():
            continue
        for py_file in sorted(root_dir.rglob("*.py")):
            rel_path = py_file.relative_to(repo_root).as_posix()
            source = py_file.read_text(encoding="utf-8")
            all_findings.extend(_find_unsafe_logging_patterns(source, rel_path))

    assert all_findings == [], "Unsafe logging patterns detected:\n" + "\n".join(all_findings)


def test_static_logging_privacy_guard_rejects_unsafe_patterns_and_allows_constants() -> None:
    direct_logger_bypass = inspect.cleandoc("""
        def f(logger):
            logger.info("homeguard_startup", extra={"extra_fields": {"phase": "phase-1"}})
    """)
    unsafe_unknown_event = inspect.cleandoc("""
        import logging
        def f(logger, log_diagnostic):
            log_diagnostic(logger, logging.INFO, "unapproved_event", {"step_id": "step-01"})
    """)
    unsafe_bad_field = inspect.cleandoc("""
        import logging
        def f(logger, log_diagnostic, child_utterance):
            log_diagnostic(logger, logging.INFO, "step_evaluated", {"transcript": child_utterance})
    """)
    unsafe_fstring = inspect.cleandoc("""
        import logging
        def f(logger, log_diagnostic, x):
            log_diagnostic(logger, logging.INFO, f"step_{x}", {"step_id": "step-01"})
    """)
    unsafe_exception = inspect.cleandoc("""
        def f(transcript):
            raise ValueError(f"bad input: {transcript}")
    """)
    unsafe_stdio = inspect.cleandoc("""
        import sys
        def f():
            print("debug")
            sys.stderr.write("err")
    """)
    safe_diagnostic = inspect.cleandoc("""
        import logging
        def f(logger, log_diagnostic):
            log_diagnostic(
                logger,
                logging.INFO,
                "step_evaluated",
                {"step_id": "step-01", "outcome": "ok"},
            )
    """)

    assert _find_unsafe_logging_patterns(direct_logger_bypass, "mod.py")
    assert _find_unsafe_logging_patterns(unsafe_unknown_event, "mod.py")
    assert _find_unsafe_logging_patterns(unsafe_bad_field, "mod.py")
    assert _find_unsafe_logging_patterns(unsafe_fstring, "mod.py")
    assert _find_unsafe_logging_patterns(unsafe_exception, "mod.py")
    stdio_findings = _find_unsafe_logging_patterns(unsafe_stdio, "mod.py")
    assert len(stdio_findings) >= 2
    assert _find_unsafe_logging_patterns(safe_diagnostic, "mod.py") == []


def test_app_runtime_telemetry_uses_log_diagnostic_and_preserves_health_endpoints(
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    app_source = (repo_root / "backend" / "homeguard" / "app.py").read_text(encoding="utf-8")
    app_tree = ast.parse(app_source, filename="backend/homeguard/app.py")

    direct_calls = [
        node.func.attr
        for node in ast.walk(app_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _LOGGER_METHOD_NAMES
    ]
    diagnostic_calls = [
        node
        for node in ast.walk(app_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "log_diagnostic"
    ]
    assert direct_calls == []
    assert len(diagnostic_calls) == 7

    app = create_app(HomeguardSettings())

    @app.get("/boom-consistency")
    async def _boom() -> dict[str, str]:
        raise RuntimeError('transcript="child spoke" password=db-secret-val')

    with TestClient(app, raise_server_exceptions=False) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["status"] == "alive"

        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json()["database_ready"] is True
        assert ready.json()["lan_exposure_allowed"] is False

        post_resp = client.post(
            "/healthz?secret_query=hidden-q",
            headers={"Authorization": "Bearer secret-auth-hdr"},
            json={"password": "hidden-body-password", "transcript": "hidden child speech"},
        )
        assert post_resp.status_code == 405

        boom_resp = client.get("/boom-consistency")
        assert boom_resp.status_code == 500
        assert boom_resp.json() == {"detail": "Internal server error"}

    stderr_out = capsys.readouterr().err
    for forbidden in (
        "hidden-q",
        "secret-auth-hdr",
        "hidden-body-password",
        "hidden child speech",
        "child spoke",
        "db-secret-val",
        "Traceback",
    ):
        assert forbidden not in stderr_out

    records = [json.loads(line) for line in stderr_out.strip().splitlines()]
    homeguard_records = [item for item in records if item["logger"] == "homeguard"]
    events = [item["message"] for item in homeguard_records]
    assert [
        e for e in events if e in ("app_startup", "http_request", "unhandled_error", "app_shutdown")
    ] == [
        "app_startup",
        "http_request",
        "http_request",
        "http_request",
        "unhandled_error",
        "app_shutdown",
    ]
    assert "db_storage_probe" in events
    for rec in homeguard_records:
        assert rec["message"] in DIAGNOSTIC_EVENTS
        assert set(rec["fields"]).issubset(DIAGNOSTIC_FIELD_ALLOWLIST)

    err_rec = next(item for item in homeguard_records if item["message"] == "unhandled_error")
    assert err_rec["fields"]["error_code"] == "UNHANDLED_SERVER_ERROR"
    assert err_rec["fields"]["outcome"] == "failed"
    assert err_rec["fields"]["status_code"] == 500
    assert err_rec["error"]["type"] == "RuntimeError"
    assert REDACTED in err_rec["error"]["detail"]
