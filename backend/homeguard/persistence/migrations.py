"""Forward-only encrypted schema migrations, 14 core tables, & privacy/audit triggers."""

from __future__ import annotations

import hashlib
import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime

from homeguard.config.logging import log_diagnostic
from homeguard.persistence.connection import SqlCipherConnection
from homeguard.persistence.errors import MigrationError

EXPECTED_CORE_TABLES: tuple[str, ...] = (
    "PARENT_ACCOUNTS",
    "AUDIT_LOGS",
    "CHILDREN",
    "ROUTINES",
    "TASK_STEPS",
    "HOUSEHOLD_FAQ",
    "DOOR_ADAPTERS",
    "DOOR_EVENTS",
    "SESSIONS",
    "SESSION_EVENTS",
    "SESSION_STEP_STATES",
    "REMINDER_JOBS",
    "PARENT_ALERTS",
    "SYSTEM_STATE",
)


def _privacy_policy_valid_sql(policy_expr: str) -> str:
    """Validate a privacy_policy JSON payload against PARENT_ACCOUNTS and AUDIT_LOGS."""
    return f"""(
        {policy_expr} IS NOT NULL
        AND json_valid({policy_expr})
        AND json_type({policy_expr}, '$.zero_transcript_mode') IN ('true', 'false')
        AND json_type({policy_expr}, '$.retain_emergency_trigger_phrase_opt_in')
            IN ('true', 'false')
        AND json_type({policy_expr}, '$.transcript_ttl_days') = 'integer'
        AND json_extract({policy_expr}, '$.transcript_ttl_days') IN (0, 7, 14, 30)
        AND NOT (
            json_extract({policy_expr}, '$.zero_transcript_mode') = 0
            AND json_extract({policy_expr}, '$.transcript_ttl_days') = 0
        )
        AND NOT (
            json_extract({policy_expr}, '$.zero_transcript_mode') = 1
            AND json_extract({policy_expr}, '$.retain_emergency_trigger_phrase_opt_in') = 0
            AND json_extract({policy_expr}, '$.transcript_ttl_days') != 0
        )
        AND json_type({policy_expr}, '$.policy_version') = 'integer'
        AND json_extract({policy_expr}, '$.policy_version') >= 1
        AND json_type({policy_expr}, '$.approved_by_parent_id') = 'text'
        AND length(trim(json_extract({policy_expr}, '$.approved_by_parent_id'))) > 0
        AND json_type({policy_expr}, '$.approved_at_utc') = 'text'
        AND julianday(json_extract({policy_expr}, '$.approved_at_utc')) IS NOT NULL
        AND json_type({policy_expr}, '$.consent_audit_event_id') = 'text'
        AND length(trim(json_extract({policy_expr}, '$.consent_audit_event_id'))) > 0
        AND json_type({policy_expr}, '$.policy_snapshot_sha256') = 'text'
        AND length(json_extract({policy_expr}, '$.policy_snapshot_sha256')) = 64
        AND EXISTS (
            SELECT 1
            FROM PARENT_ACCOUNTS AS p
            WHERE p.id = json_extract({policy_expr}, '$.approved_by_parent_id')
              AND p.role = 'ADMIN_PARENT'
              AND p.active = 1
        )
        AND EXISTS (
            SELECT 1
            FROM AUDIT_LOGS AS a
            WHERE a.event_id = json_extract({policy_expr}, '$.consent_audit_event_id')
              AND a.action = 'PRIVACY_CONSENT_UPDATED'
              AND a.actor_role = 'ADMIN_PARENT'
              AND a.outcome = 'SUCCEEDED'
              AND a.actor_id = json_extract({policy_expr}, '$.approved_by_parent_id')
              AND json_valid(a.after_state_json)
              AND json_type(a.after_state_json, '$.zero_transcript_mode')
                  = json_type({policy_expr}, '$.zero_transcript_mode')
              AND json_extract(a.after_state_json, '$.zero_transcript_mode')
                  = json_extract({policy_expr}, '$.zero_transcript_mode')
              AND json_type(a.after_state_json, '$.retain_emergency_trigger_phrase_opt_in')
                  = json_type({policy_expr}, '$.retain_emergency_trigger_phrase_opt_in')
              AND json_extract(a.after_state_json, '$.retain_emergency_trigger_phrase_opt_in')
                  = json_extract({policy_expr}, '$.retain_emergency_trigger_phrase_opt_in')
              AND json_type(a.after_state_json, '$.transcript_ttl_days') = 'integer'
              AND json_extract(a.after_state_json, '$.transcript_ttl_days')
                  = json_extract({policy_expr}, '$.transcript_ttl_days')
              AND json_extract(a.after_state_json, '$.approved_by_parent_id')
                  = json_extract({policy_expr}, '$.approved_by_parent_id')
              AND json_extract(a.after_state_json, '$.approved_at_utc')
                  = json_extract({policy_expr}, '$.approved_at_utc')
              AND json_extract(a.after_state_json, '$.policy_version')
                  = json_extract({policy_expr}, '$.policy_version')
              AND json_extract(a.after_state_json, '$.policy_snapshot_sha256')
                  = json_extract({policy_expr}, '$.policy_snapshot_sha256')
        )
    )"""


def _build_session_event_transcript_guard_sql(trigger_name: str, timing_op: str) -> str:
    """Build BEFORE INSERT / BEFORE UPDATE privacy trigger on SESSION_EVENTS."""
    policy_lookup = "(SELECT s.value_json FROM SYSTEM_STATE AS s WHERE s.key = 'privacy_policy')"
    policy_valid = _privacy_policy_valid_sql(policy_lookup)
    return f"""
    CREATE TRIGGER IF NOT EXISTS {trigger_name}
    {timing_op} ON SESSION_EVENTS
    FOR EACH ROW
    WHEN NEW.transcript_text_nullable IS NOT NULL
    BEGIN
        SELECT CASE
            WHEN NOT {policy_valid} THEN
                RAISE(
                    ABORT,
                    'SESSION_EVENTS transcript write rejected: invalid privacy consent policy'
                )
            WHEN NEW.transcript_expires_at_utc IS NULL
              OR julianday(NEW.transcript_expires_at_utc) IS NULL
              OR julianday(NEW.created_at_utc) IS NULL
              OR julianday(NEW.transcript_expires_at_utc) <= julianday(NEW.created_at_utc) THEN
                RAISE(
                    ABORT,
                    'SESSION_EVENTS transcript write rejected: invalid transcript_expires_at_utc'
                )
            WHEN json_extract({policy_lookup}, '$.zero_transcript_mode') = 1
              AND NOT (
                  json_extract({policy_lookup}, '$.retain_emergency_trigger_phrase_opt_in') = 1
                  AND NEW.event_type = 'EMERGENCY_TRIGGER'
              ) THEN
                RAISE(
                    ABORT,
                    'SESSION_EVENTS transcript write rejected: Zero-Transcript Mode active'
                )
            WHEN julianday(NEW.transcript_expires_at_utc) > (
                julianday(NEW.created_at_utc)
                + json_extract({policy_lookup}, '$.transcript_ttl_days')
                + 0.0001
            ) THEN
                RAISE(
                    ABORT,
                    'SESSION_EVENTS transcript write rejected: expiry exceeds approved TTL'
                )
        END AS _privacy_check;
    END;
    """


def _build_v1_sql() -> str:
    """Construct forward-only Migration v1 DDL for all 14 core tables and safety triggers."""
    system_policy_valid = _privacy_policy_valid_sql("NEW.value_json")
    session_insert_guard = _build_session_event_transcript_guard_sql(
        "trg_session_events_privacy_insert", "BEFORE INSERT"
    )
    session_update_guard = _build_session_event_transcript_guard_sql(
        "trg_session_events_privacy_update", "BEFORE UPDATE"
    )
    return f"""
    CREATE TABLE IF NOT EXISTS PARENT_ACCOUNTS (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        argon2_hash TEXT NOT NULL,
        totp_secret_enc TEXT,
        role TEXT NOT NULL CHECK(role IN ('ADMIN_PARENT', 'CAREGIVER')),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
        created_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS AUDIT_LOGS (
        event_id TEXT PRIMARY KEY,
        transition_idempotency_key TEXT,
        timestamp_utc TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        actor_role TEXT NOT NULL CHECK(actor_role IN ('ADMIN_PARENT', 'CAREGIVER', 'SYSTEM')),
        source_ip TEXT NOT NULL,
        action TEXT NOT NULL,
        target_id TEXT NOT NULL,
        before_state_json TEXT NOT NULL CHECK(json_valid(before_state_json)),
        after_state_json TEXT NOT NULL CHECK(json_valid(after_state_json)),
        outcome TEXT NOT NULL
    );

    CREATE UNIQUE INDEX IF NOT EXISTS uq_audit_logs_idem
        ON AUDIT_LOGS(transition_idempotency_key)
        WHERE transition_idempotency_key IS NOT NULL;

    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
    BEFORE UPDATE ON AUDIT_LOGS
    BEGIN
        SELECT RAISE(ABORT, 'AUDIT_LOGS is append-only; UPDATE prohibited');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
    BEFORE DELETE ON AUDIT_LOGS
    BEGIN
        SELECT RAISE(ABORT, 'AUDIT_LOGS is append-only; DELETE prohibited');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_consent_actor_role
    BEFORE INSERT ON AUDIT_LOGS
    WHEN NEW.action = 'PRIVACY_CONSENT_UPDATED' AND NEW.actor_role != 'ADMIN_PARENT'
    BEGIN
        SELECT RAISE(ABORT, 'PRIVACY_CONSENT_UPDATED requires actor_role=ADMIN_PARENT');
    END;

    CREATE TABLE IF NOT EXISTS CHILDREN (
        id TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        age_years INTEGER NOT NULL CHECK(age_years BETWEEN 1 AND 17),
        tts_rate REAL NOT NULL DEFAULT 1.0,
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
    );

    CREATE TABLE IF NOT EXISTS ROUTINES (
        id TEXT PRIMARY KEY,
        child_id TEXT NOT NULL REFERENCES CHILDREN(id) ON DELETE RESTRICT,
        name TEXT NOT NULL,
        weekday_mask INTEGER NOT NULL CHECK(weekday_mask BETWEEN 0 AND 127),
        window_start_local TEXT NOT NULL,
        window_end_local TEXT NOT NULL,
        cutoff_local TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
    );

    CREATE TABLE IF NOT EXISTS TASK_STEPS (
        id TEXT PRIMARY KEY,
        routine_id TEXT NOT NULL REFERENCES ROUTINES(id) ON DELETE CASCADE,
        step_order INTEGER NOT NULL CHECK(step_order >= 1),
        title TEXT NOT NULL,
        prompt_template TEXT NOT NULL,
        verification_mode TEXT NOT NULL CHECK(
            verification_mode IN (
                'SENSOR_VERIFIED',
                'PARENT_VERIFIED',
                'CHILD_REPORTED',
                'DURATION_ELAPSED',
                'UNVERIFIED'
            )
        ),
        sensor_id TEXT,
        expected_sensor_event TEXT,
        established_physical_fact TEXT,
        is_blocking INTEGER NOT NULL DEFAULT 0 CHECK(is_blocking IN (0, 1)),
        reminder_interval_sec INTEGER NOT NULL CHECK(reminder_interval_sec >= 60),
        max_reminders INTEGER NOT NULL CHECK(max_reminders BETWEEN 1 AND 5),
        CHECK(
            verification_mode != 'SENSOR_VERIFIED'
            OR (
                sensor_id IS NOT NULL AND length(trim(sensor_id)) > 0
                AND expected_sensor_event IS NOT NULL
                AND length(trim(expected_sensor_event)) > 0
                AND established_physical_fact IS NOT NULL
                AND length(trim(established_physical_fact)) > 0
            )
        ),
        UNIQUE(routine_id, step_order)
    );

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_FAQ (
        id TEXT PRIMARY KEY,
        topic_tags TEXT NOT NULL,
        question_examples TEXT NOT NULL,
        approved_answer TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
    );

    CREATE TABLE IF NOT EXISTS DOOR_ADAPTERS (
        id TEXT PRIMARY KEY,
        adapter_type TEXT NOT NULL,
        door_name TEXT NOT NULL,
        config_enc_json TEXT NOT NULL CHECK(json_valid(config_enc_json)),
        last_heartbeat_utc TEXT,
        health_status TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS DOOR_EVENTS (
        id TEXT PRIMARY KEY,
        adapter_id TEXT NOT NULL REFERENCES DOOR_ADAPTERS(id) ON DELETE RESTRICT,
        external_event_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        occurred_at_utc TEXT NOT NULL,
        disposition TEXT NOT NULL,
        UNIQUE(adapter_id, external_event_id)
    );

    CREATE TABLE IF NOT EXISTS SESSIONS (
        id TEXT PRIMARY KEY,
        child_id TEXT NOT NULL REFERENCES CHILDREN(id) ON DELETE RESTRICT,
        routine_id TEXT NOT NULL REFERENCES ROUTINES(id) ON DELETE RESTRICT,
        trigger_door_event_id TEXT REFERENCES DOOR_EVENTS(id) ON DELETE RESTRICT,
        arrival_status TEXT NOT NULL CHECK(
            arrival_status IN (
                'DOOR_OPEN_DETECTED',
                'CHILD_SELF_CONFIRMED',
                'PARENT_CONFIRMED',
                'UNCONFIRMED_DISMISSED'
            )
        ),
        fsm_state TEXT NOT NULL CHECK(
            fsm_state IN (
                'IDLE',
                'ARRIVAL_CONFIRMATION',
                'SESSION_ACTIVE',
                'TASK_PROMPTING',
                'AWAITING_COMPLETION',
                'REMINDER_COOLDOWN',
                'HELP_INTERRUPT',
                'STEP_RESOLVED',
                'STEP_CANNOT_COMPLETE',
                'ESCALATED_UNVERIFIED',
                'ESCALATED_HELP',
                'PARENT_PAUSED',
                'SESSION_COMPLETE',
                'DEGRADED_RECOVERY_MODE',
                'EMERGENCY_ACTIVE'
            )
        ),
        current_step_id TEXT REFERENCES TASK_STEPS(id) ON DELETE RESTRICT,
        completion_idempotency_key TEXT,
        started_at_utc TEXT NOT NULL,
        ended_at_utc TEXT
    );

    CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_completion_idem
        ON SESSIONS(completion_idempotency_key)
        WHERE completion_idempotency_key IS NOT NULL;

    CREATE TABLE IF NOT EXISTS SESSION_EVENTS (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES SESSIONS(id) ON DELETE RESTRICT,
        transition_idempotency_key TEXT UNIQUE,
        event_type TEXT NOT NULL CHECK(
            event_type IN (
                'ARRIVAL_PROMPT',
                'CHILD_UTTERANCE',
                'HELP_QUESTION',
                'FAQ_ANSWER',
                'REMINDER_SENT',
                'EMERGENCY_TRIGGER',
                'SESSION_END'
            )
        ),
        actor TEXT NOT NULL CHECK(actor IN ('SYSTEM', 'CHILD', 'PARENT')),
        structured_payload_json TEXT NOT NULL CHECK(json_valid(structured_payload_json)),
        transcript_text_nullable TEXT,
        created_at_utc TEXT NOT NULL,
        transcript_expires_at_utc TEXT
    );

    {session_insert_guard}
    {session_update_guard}

    CREATE TABLE IF NOT EXISTS SESSION_STEP_STATES (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES SESSIONS(id) ON DELETE RESTRICT,
        step_id TEXT NOT NULL REFERENCES TASK_STEPS(id) ON DELETE RESTRICT,
        transition_idempotency_key TEXT NOT NULL,
        verification_status TEXT NOT NULL CHECK(
            verification_status IN (
                'SENSOR_VERIFIED',
                'PARENT_VERIFIED',
                'CHILD_REPORTED',
                'DURATION_ELAPSED',
                'UNVERIFIED'
            )
        ),
        reason TEXT,
        completed_at_utc TEXT NOT NULL,
        UNIQUE(session_id, step_id, transition_idempotency_key)
    );

    CREATE TABLE IF NOT EXISTS REMINDER_JOBS (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES SESSIONS(id) ON DELETE RESTRICT,
        step_id TEXT NOT NULL REFERENCES TASK_STEPS(id) ON DELETE RESTRICT,
        idempotency_key TEXT NOT NULL UNIQUE,
        attempt_no INTEGER NOT NULL CHECK(attempt_no >= 1),
        remaining_pause_sec INTEGER CHECK(remaining_pause_sec IS NULL OR remaining_pause_sec >= 0),
        due_at_utc TEXT NOT NULL,
        last_fired_at_utc TEXT,
        status TEXT NOT NULL CHECK(
            status IN ('PENDING', 'CLAIMED', 'FIRED', 'PAUSED_FOR_HELP', 'CANCELLED')
        )
    );

    CREATE TABLE IF NOT EXISTS PARENT_ALERTS (
        id TEXT PRIMARY KEY,
        session_id TEXT REFERENCES SESSIONS(id) ON DELETE RESTRICT,
        transition_idempotency_key TEXT,
        severity TEXT NOT NULL,
        category TEXT NOT NULL,
        message TEXT NOT NULL,
        acknowledged_by TEXT REFERENCES PARENT_ACCOUNTS(id) ON DELETE RESTRICT,
        acknowledged_at_utc TEXT,
        created_at_utc TEXT NOT NULL
    );

    CREATE UNIQUE INDEX IF NOT EXISTS uq_parent_alerts_idem
        ON PARENT_ALERTS(transition_idempotency_key)
        WHERE transition_idempotency_key IS NOT NULL;

    CREATE TABLE IF NOT EXISTS SYSTEM_STATE (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL CHECK(json_valid(value_json)),
        updated_at_utc TEXT NOT NULL
    );

    CREATE TRIGGER IF NOT EXISTS trg_system_state_privacy_insert
    BEFORE INSERT ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_policy' AND NOT {system_policy_valid}
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_policy rejected: invalid snapshot or ADMIN_PARENT consent'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_privacy_update
    BEFORE UPDATE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN (NEW.key = 'privacy_policy' OR OLD.key = 'privacy_policy')
      AND NOT {system_policy_valid}
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_policy update rejected: invalid snapshot or ADMIN_PARENT consent'
        );
    END;
    """


def _build_v2_sql() -> str:
    """Forward-only Migration v2: prevent un-audited deletion of privacy_policy."""
    return """
    CREATE TRIGGER IF NOT EXISTS trg_system_state_privacy_delete
    BEFORE DELETE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN OLD.key = 'privacy_policy'
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_policy delete prohibited; use privacy consent revocation'
        );
    END;
    """


def _build_v3_sql() -> str:
    """Forward-only Migration v3: enforce CLEANUP_PENDING fail-closed privacy & deletion guards."""
    return """
    CREATE TRIGGER IF NOT EXISTS trg_system_state_privacy_cleanup_block_insert
    BEFORE INSERT ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_policy'
      AND (
        json_extract(NEW.value_json, '$.zero_transcript_mode') = 0
        OR json_extract(NEW.value_json, '$.retain_emergency_trigger_phrase_opt_in') = 1
      )
      AND EXISTS (
        SELECT 1 FROM SYSTEM_STATE AS st
        WHERE st.key = 'privacy_cleanup_state'
          AND json_extract(st.value_json, '$.status') = 'CLEANUP_PENDING'
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_policy expansion blocked: pending privacy cleanup incomplete'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_privacy_cleanup_block_update
    BEFORE UPDATE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_policy'
      AND (
        json_extract(NEW.value_json, '$.zero_transcript_mode') = 0
        OR json_extract(NEW.value_json, '$.retain_emergency_trigger_phrase_opt_in') = 1
      )
      AND EXISTS (
        SELECT 1 FROM SYSTEM_STATE AS st
        WHERE st.key = 'privacy_cleanup_state'
          AND json_extract(st.value_json, '$.status') = 'CLEANUP_PENDING'
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_policy update blocked: pending privacy cleanup incomplete'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_delete_guard
    BEFORE DELETE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN OLD.key = 'privacy_cleanup_state'
      AND json_extract(OLD.value_json, '$.status') = 'CLEANUP_PENDING'
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_cleanup_state delete prohibited while CLEANUP_PENDING'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_complete_audit_guard
    BEFORE UPDATE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_cleanup_state'
      AND json_extract(NEW.value_json, '$.status') = 'CLEANUP_COMPLETE'
      AND NOT EXISTS (
        SELECT 1 FROM AUDIT_LOGS AS a
        WHERE a.event_id = json_extract(NEW.value_json, '$.cleanup_audit_event_id')
          AND a.actor_role = 'SYSTEM'
          AND a.action = 'PRIVACY_CLEANUP_COMPLETED'
          AND a.outcome = 'SUCCEEDED'
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE CLEANUP_COMPLETE requires SYSTEM PRIVACY_CLEANUP_COMPLETED audit'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_session_events_cleanup_pending_insert
    BEFORE INSERT ON SESSION_EVENTS
    FOR EACH ROW
    WHEN NEW.transcript_text_nullable IS NOT NULL
      AND EXISTS (
        SELECT 1 FROM SYSTEM_STATE AS st
        WHERE st.key = 'privacy_cleanup_state'
          AND json_extract(st.value_json, '$.status') = 'CLEANUP_PENDING'
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SESSION_EVENTS transcript insert blocked while CLEANUP_PENDING'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_session_events_cleanup_pending_update
    BEFORE UPDATE ON SESSION_EVENTS
    FOR EACH ROW
    WHEN NEW.transcript_text_nullable IS NOT NULL
      AND EXISTS (
        SELECT 1 FROM SYSTEM_STATE AS st
        WHERE st.key = 'privacy_cleanup_state'
          AND json_extract(st.value_json, '$.status') = 'CLEANUP_PENDING'
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SESSION_EVENTS transcript update blocked while CLEANUP_PENDING'
        );
    END;
    """


def _build_v4_sql() -> str:
    """Forward-only Migration v4: block SYSTEM_STATE renames, bogus statuses, & bad inserts."""
    return """
    CREATE TRIGGER IF NOT EXISTS trg_system_state_protected_key_rename_guard
    BEFORE UPDATE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN (
        OLD.key IN ('privacy_policy', 'privacy_cleanup_state')
        OR NEW.key IN ('privacy_policy', 'privacy_cleanup_state')
    )
      AND OLD.key != NEW.key
    BEGIN
        SELECT RAISE(ABORT, 'SYSTEM_STATE protected key rename prohibited');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_status_update_guard
    BEFORE UPDATE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_cleanup_state'
      AND (
        json_type(NEW.value_json, '$.status') != 'text'
        OR json_extract(NEW.value_json, '$.status') NOT IN ('CLEANUP_PENDING', 'CLEANUP_COMPLETE')
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_cleanup_state status must be CLEANUP_PENDING or CLEANUP_COMPLETE'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_insert_guard
    BEFORE INSERT ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_cleanup_state'
      AND (
        json_type(NEW.value_json, '$.status') != 'text'
        OR json_extract(NEW.value_json, '$.status') NOT IN ('CLEANUP_PENDING', 'CLEANUP_COMPLETE')
        OR (
          json_extract(NEW.value_json, '$.status') = 'CLEANUP_PENDING'
          AND (
            json_type(NEW.value_json, '$.target_policy_version') != 'integer'
            OR json_extract(NEW.value_json, '$.target_policy_version') < 1
          )
        )
        OR (
          json_extract(NEW.value_json, '$.status') = 'CLEANUP_COMPLETE'
          AND NOT EXISTS (
            SELECT 1 FROM AUDIT_LOGS AS a
            WHERE a.event_id = json_extract(NEW.value_json, '$.cleanup_audit_event_id')
              AND a.actor_role = 'SYSTEM'
              AND a.action = 'PRIVACY_CLEANUP_COMPLETED'
              AND a.target_id = 'privacy_cleanup_state'
              AND a.outcome = 'SUCCEEDED'
          )
        )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE privacy_cleanup_state insert rejected: invalid state or missing audit'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_complete_unscrubbed_update
    BEFORE UPDATE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_cleanup_state'
      AND json_extract(NEW.value_json, '$.status') = 'CLEANUP_COMPLETE'
      AND EXISTS (
        SELECT 1 FROM SYSTEM_STATE AS p
        WHERE p.key = 'privacy_policy'
          AND json_extract(p.value_json, '$.zero_transcript_mode') = 1
          AND EXISTS (
            SELECT 1 FROM SESSION_EVENTS AS se
            WHERE (
              se.transcript_text_nullable IS NOT NULL
              OR se.transcript_expires_at_utc IS NOT NULL
            )
              AND (
                json_extract(p.value_json, '$.retain_emergency_trigger_phrase_opt_in') = 0
                OR se.event_type != 'EMERGENCY_TRIGGER'
              )
          )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE CLEANUP_COMPLETE blocked: unscrubbed disallowed transcripts remain'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_complete_unscrubbed_insert
    BEFORE INSERT ON SYSTEM_STATE
    FOR EACH ROW
    WHEN NEW.key = 'privacy_cleanup_state'
      AND json_extract(NEW.value_json, '$.status') = 'CLEANUP_COMPLETE'
      AND EXISTS (
        SELECT 1 FROM SYSTEM_STATE AS p
        WHERE p.key = 'privacy_policy'
          AND json_extract(p.value_json, '$.zero_transcript_mode') = 1
          AND EXISTS (
            SELECT 1 FROM SESSION_EVENTS AS se
            WHERE (
              se.transcript_text_nullable IS NOT NULL
              OR se.transcript_expires_at_utc IS NOT NULL
            )
              AND (
                json_extract(p.value_json, '$.retain_emergency_trigger_phrase_opt_in') = 0
                OR se.event_type != 'EMERGENCY_TRIGGER'
              )
          )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'SYSTEM_STATE CLEANUP_COMPLETE blocked: unscrubbed disallowed transcripts remain'
        );
    END;

    CREATE TRIGGER IF NOT EXISTS trg_system_state_cleanup_delete_always_guard
    BEFORE DELETE ON SYSTEM_STATE
    FOR EACH ROW
    WHEN OLD.key = 'privacy_cleanup_state'
    BEGIN
        SELECT RAISE(ABORT, 'SYSTEM_STATE privacy_cleanup_state delete prohibited');
    END;
    """


def _build_v5_sql() -> str:
    """Migration v5: track mandatory TOTP requirement flag cleanly without auto-enrolling."""
    return """
    ALTER TABLE PARENT_ACCOUNTS
        ADD COLUMN totp_required INTEGER NOT NULL DEFAULT 0 CHECK(totp_required IN (0, 1));
    """


def _build_v6_sql() -> str:
    """Migration v6: encrypted Gmail OAuth connections, synced references, and proposed tasks."""
    return """
    CREATE TABLE IF NOT EXISTS GMAIL_CONNECTIONS (
        account_id TEXT PRIMARY KEY REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        status TEXT NOT NULL CHECK(
            status IN ('DISCONNECTED', 'CONNECTED', 'TOKEN_EXPIRED', 'REVOKED', 'ERROR')
        ),
        granted_scope TEXT NOT NULL,
        token_json_enc TEXT NOT NULL,
        token_expires_at_utc TEXT,
        account_hint TEXT,
        last_sync_at_utc TEXT,
        last_sync_status TEXT,
        last_error_code TEXT,
        updated_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS GMAIL_SYNCED_SOURCES (
        message_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        thread_id TEXT,
        subject_summary TEXT NOT NULL,
        sender_label TEXT NOT NULL,
        received_at_utc TEXT,
        classification TEXT NOT NULL CHECK(classification IN ('RELEVANT', 'IGNORED')),
        source_reference TEXT NOT NULL,
        synced_at_utc TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_gmail_sources_account_synced
        ON GMAIL_SYNCED_SOURCES(account_id, synced_at_utc DESC);

    CREATE TABLE IF NOT EXISTS PROPOSED_WEEKLY_TASKS (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        fingerprint_sha256 TEXT NOT NULL,
        source_message_id TEXT REFERENCES GMAIL_SYNCED_SOURCES(message_id) ON DELETE SET NULL,
        source_reference TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        category TEXT NOT NULL CHECK(
            category IN (
                'HOMEWORK',
                'EXAM',
                'SCHOOL_EVENT',
                'PROJECT',
                'EXTRACURRICULAR',
                'CLASS_TUITION',
                'PARENT_TEACHER',
                'RECURRING_RESPONSIBILITY'
            )
        ),
        activity_kind TEXT NOT NULL CHECK(activity_kind IN ('DEADLINE', 'SCHEDULED_ACTIVITY')),
        weekday TEXT NOT NULL CHECK(
            weekday IN (
                'MONDAY',
                'TUESDAY',
                'WEDNESDAY',
                'THURSDAY',
                'FRIDAY',
                'SATURDAY',
                'SUNDAY',
                'UNSCHEDULED'
            )
        ),
        due_date_local TEXT,
        scheduled_time_local TEXT,
        duration_minutes INTEGER NOT NULL DEFAULT 30 CHECK(duration_minutes BETWEEN 5 AND 480),
        recurrence TEXT NOT NULL CHECK(recurrence IN ('ONCE', 'WEEKLY', 'WEEKDAYS', 'DAILY')),
        confidence TEXT NOT NULL CHECK(confidence IN ('HIGH', 'MEDIUM', 'LOW')),
        ambiguity_note TEXT,
        status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK(
            status IN ('PROPOSED', 'APPROVED', 'REJECTED')
        ),
        approved_routine_id TEXT REFERENCES ROUTINES(id) ON DELETE SET NULL,
        approved_step_id TEXT,
        extracted_at_utc TEXT NOT NULL,
        reviewed_at_utc TEXT,
        reviewed_by_account_id TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_proposed_weekly_tasks_account_status
        ON PROPOSED_WEEKLY_TASKS(account_id, status, weekday);
    CREATE INDEX IF NOT EXISTS idx_proposed_weekly_tasks_fingerprint
        ON PROPOSED_WEEKLY_TASKS(account_id, fingerprint_sha256);
    """


def _build_v7_sql() -> str:
    """Migration v7: Family Intelligence, Chores, Resources, Memory, Devices, & Maintenance."""
    return """
    CREATE TABLE IF NOT EXISTS HOUSEHOLDS (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        locale TEXT NOT NULL DEFAULT 'en-US',
        timezone_name TEXT NOT NULL DEFAULT 'Local',
        created_at_utc TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS FAMILY_MEMBERS (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        display_name TEXT NOT NULL,
        member_role TEXT NOT NULL CHECK(
            member_role IN ('ADMIN_PARENT', 'ADULT', 'CAREGIVER', 'CHILD', 'GRANDPARENT', 'GUEST')
        ),
        linked_account_id TEXT REFERENCES PARENT_ACCOUNTS(id) ON DELETE SET NULL,
        birthday_mm_dd TEXT,
        preferences_json TEXT NOT NULL DEFAULT '{}',
        private_notes_enc TEXT,
        visibility_scope TEXT NOT NULL DEFAULT 'HOUSEHOLD_SHARED' CHECK(
            visibility_scope IN ('HOUSEHOLD_SHARED', 'PARENT_PRIVATE')
        ),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
        created_at_utc TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_family_members_household
        ON FAMILY_MEMBERS(household_id, active);

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_ANNOUNCEMENTS (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        author_account_id TEXT NOT NULL,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        audience TEXT NOT NULL DEFAULT 'ALL_MEMBERS' CHECK(
            audience IN ('ALL_MEMBERS', 'ADULTS_ONLY', 'CHILDREN')
        ),
        pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1)),
        created_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS IMPORTANT_DATES (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        date_mm_dd TEXT NOT NULL,
        full_date_local TEXT,
        category TEXT NOT NULL CHECK(
            category IN ('BIRTHDAY', 'SCHOOL_HOLIDAY', 'APPOINTMENT', 'FAMILY_EVENT')
        ),
        member_id TEXT REFERENCES FAMILY_MEMBERS(id) ON DELETE SET NULL,
        visibility_scope TEXT NOT NULL DEFAULT 'HOUSEHOLD_SHARED' CHECK(
            visibility_scope IN ('HOUSEHOLD_SHARED', 'PARENT_PRIVATE')
        ),
        created_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_CHORES (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        assigned_member_id TEXT REFERENCES FAMILY_MEMBERS(id) ON DELETE SET NULL,
        assigned_member_name TEXT NOT NULL,
        recurrence TEXT NOT NULL DEFAULT 'ONCE' CHECK(
            recurrence IN ('ONCE', 'DAILY', 'WEEKDAYS', 'WEEKLY')
        ),
        weekday TEXT NOT NULL DEFAULT 'UNSCHEDULED',
        age_appropriate_note TEXT,
        due_date_local TEXT,
        status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'COMPLETED')),
        reminder_count INTEGER NOT NULL DEFAULT 0 CHECK(reminder_count >= 0),
        max_reminders INTEGER NOT NULL DEFAULT 3 CHECK(max_reminders BETWEEN 1 AND 3),
        completed_at_utc TEXT,
        completed_by TEXT,
        created_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_RESOURCES (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN ('GROCERY', 'PANTRY', 'ESSENTIAL')),
        quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity >= 0),
        unit TEXT NOT NULL DEFAULT 'item',
        low_stock_threshold INTEGER NOT NULL DEFAULT 1 CHECK(low_stock_threshold >= 0),
        expires_on_local TEXT,
        is_recurring INTEGER NOT NULL DEFAULT 0 CHECK(is_recurring IN (0, 1)),
        in_shopping_list INTEGER NOT NULL DEFAULT 0 CHECK(in_shopping_list IN (0, 1)),
        updated_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_MEMORY (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        owner_account_id TEXT NOT NULL,
        category TEXT NOT NULL CHECK(
            category IN (
                'PREFERENCE',
                'HOUSEHOLD_INSTRUCTION',
                'APPLIANCE_INFO',
                'IMPORTANT_DATE',
                'MAINTENANCE_NOTE',
                'ROUTINE_NOTE'
            )
        ),
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        visibility_scope TEXT NOT NULL DEFAULT 'HOUSEHOLD_SHARED' CHECK(
            visibility_scope IN ('HOUSEHOLD_SHARED', 'PARENT_PRIVATE')
        ),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
        created_at_utc TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS HOME_DEVICES (
        id TEXT PRIMARY KEY,
        source TEXT NOT NULL CHECK(source IN ('home_assistant', 'simulator', 'switchbot_deferred')),
        entity_id TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        domain TEXT NOT NULL CHECK(
            domain IN ('door', 'lock', 'light', 'climate', 'sensor', 'appliance', 'switch')
        ),
        state_text TEXT NOT NULL,
        attributes_json TEXT NOT NULL DEFAULT '{}',
        controllable INTEGER NOT NULL DEFAULT 0 CHECK(controllable IN (0, 1)),
        available INTEGER NOT NULL DEFAULT 1 CHECK(available IN (0, 1)),
        last_seen_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS MAINTENANCE_REMINDERS (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        area TEXT NOT NULL,
        interval_days INTEGER NOT NULL DEFAULT 90 CHECK(interval_days >= 1),
        next_due_local TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'COMPLETED')),
        last_completed_utc TEXT
    );
    """


@dataclass(frozen=True, slots=True)
class Migration:
    """Single forward-only SQL migration step."""

    version: int
    name: str
    sql: str

    @property
    def checksum_sha256(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def _build_v8_sql() -> str:
    """Add SESSION_DATES and occurrence-based CHORE_OCCURRENCES tables."""
    return """
    CREATE TABLE IF NOT EXISTS SESSION_DATES (
        session_id TEXT PRIMARY KEY REFERENCES SESSIONS(id) ON DELETE CASCADE,
        household_date_local TEXT NOT NULL
    );

    INSERT OR IGNORE INTO SESSION_DATES (session_id, household_date_local)
    SELECT id, substr(started_at_utc, 1, 10)
    FROM SESSIONS;

    CREATE INDEX IF NOT EXISTS idx_session_dates_local
        ON SESSION_DATES(household_date_local);

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_CHORES_V8 (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        assigned_member_id TEXT REFERENCES FAMILY_MEMBERS(id) ON DELETE SET NULL,
        assigned_member_name TEXT NOT NULL,
        recurrence TEXT NOT NULL DEFAULT 'ONCE' CHECK(
            recurrence IN ('ONCE', 'DAILY', 'WEEKDAYS', 'WEEKLY', 'CUSTOM')
        ),
        weekday TEXT NOT NULL DEFAULT 'UNSCHEDULED',
        age_appropriate_note TEXT,
        due_date_local TEXT,
        status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'COMPLETED')),
        reminder_count INTEGER NOT NULL DEFAULT 0 CHECK(reminder_count >= 0),
        max_reminders INTEGER NOT NULL DEFAULT 3 CHECK(max_reminders BETWEEN 1 AND 3),
        completed_at_utc TEXT,
        completed_by TEXT,
        created_at_utc TEXT NOT NULL,
        recurrence_days TEXT,
        interval_days INTEGER NOT NULL DEFAULT 1 CHECK(interval_days >= 1)
    );

    INSERT INTO HOUSEHOLD_CHORES_V8 (
        id, household_id, title, assigned_member_id, assigned_member_name,
        recurrence, weekday, age_appropriate_note, due_date_local,
        status, reminder_count, max_reminders, completed_at_utc,
        completed_by, created_at_utc, recurrence_days, interval_days
    )
    SELECT
        id, household_id, title, assigned_member_id, assigned_member_name,
        recurrence, weekday, age_appropriate_note, due_date_local,
        status, reminder_count, max_reminders, completed_at_utc,
        completed_by, created_at_utc, NULL, 1
    FROM HOUSEHOLD_CHORES;

    DROP TABLE HOUSEHOLD_CHORES;
    ALTER TABLE HOUSEHOLD_CHORES_V8 RENAME TO HOUSEHOLD_CHORES;

    CREATE TABLE IF NOT EXISTS CHORE_OCCURRENCES (
        id TEXT PRIMARY KEY,
        chore_id TEXT NOT NULL REFERENCES HOUSEHOLD_CHORES(id) ON DELETE CASCADE,
        household_id TEXT NOT NULL REFERENCES HOUSEHOLDS(id) ON DELETE CASCADE,
        occurrence_date_local TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'COMPLETED')),
        verification_status TEXT CHECK(
            verification_status IS NULL OR verification_status IN (
                'SENSOR_VERIFIED',
                'PARENT_VERIFIED',
                'CHILD_REPORTED',
                'DURATION_ELAPSED',
                'UNVERIFIED'
            )
        ),
        reminder_count INTEGER NOT NULL DEFAULT 0 CHECK(reminder_count >= 0),
        completed_at_utc TEXT,
        completed_by TEXT,
        created_at_utc TEXT NOT NULL,
        UNIQUE(chore_id, occurrence_date_local)
    );

    CREATE INDEX IF NOT EXISTS idx_chore_occurrences_date
        ON CHORE_OCCURRENCES(household_id, occurrence_date_local, status);

    INSERT OR IGNORE INTO CHORE_OCCURRENCES (
        id, chore_id, household_id, occurrence_date_local, status,
        verification_status, reminder_count, completed_at_utc, completed_by,
        created_at_utc
    )
    SELECT
        'occ-' || id || '-' || COALESCE(
            substr(completed_at_utc, 1, 10), due_date_local, substr(created_at_utc, 1, 10)
        ),
        id,
        household_id,
        COALESCE(substr(completed_at_utc, 1, 10), due_date_local, substr(created_at_utc, 1, 10)),
        status,
        CASE WHEN status = 'COMPLETED' THEN 'PARENT_VERIFIED' ELSE 'UNVERIFIED' END,
        reminder_count,
        completed_at_utc,
        completed_by,
        created_at_utc
    FROM HOUSEHOLD_CHORES
    WHERE status = 'COMPLETED' OR recurrence = 'ONCE';
    """


def _build_v9_sql() -> str:
    """Forward-only Migration v9: policies, step dependencies, decisions, exceptions, & actions."""
    return """
    CREATE TABLE IF NOT EXISTS HOUSEHOLD_POLICIES (
        policy_id TEXT PRIMARY KEY,
        require_parent_confirm_for_routine INTEGER NOT NULL DEFAULT 0 CHECK(
            require_parent_confirm_for_routine IN (0, 1)
        ),
        arrival_confirm_timeout_sec INTEGER NOT NULL DEFAULT 300 CHECK(
            arrival_confirm_timeout_sec >= 10
        ),
        routine_overdue_threshold_sec INTEGER NOT NULL DEFAULT 900 CHECK(
            routine_overdue_threshold_sec >= 30
        ),
        reminder_interval_sec INTEGER NOT NULL DEFAULT 180 CHECK(reminder_interval_sec >= 60),
        max_reminders INTEGER NOT NULL DEFAULT 3 CHECK(max_reminders BETWEEN 1 AND 5),
        auto_start_routine_on_confirmed_arrival INTEGER NOT NULL DEFAULT 1 CHECK(
            auto_start_routine_on_confirmed_arrival IN (0, 1)
        ),
        auto_escalate_unconfirmed_arrival INTEGER NOT NULL DEFAULT 1 CHECK(
            auto_escalate_unconfirmed_arrival IN (0, 1)
        ),
        auto_pause_blocked_routine INTEGER NOT NULL DEFAULT 1 CHECK(
            auto_pause_blocked_routine IN (0, 1)
        ),
        allow_automatic_unlock INTEGER NOT NULL DEFAULT 0 CHECK(allow_automatic_unlock = 0),
        notification_preferences_json TEXT NOT NULL CHECK(
            json_valid(notification_preferences_json)
        ),
        device_permissions_json TEXT NOT NULL CHECK(json_valid(device_permissions_json)),
        emergency_rules_json TEXT NOT NULL CHECK(json_valid(emergency_rules_json)),
        privacy_mode TEXT NOT NULL DEFAULT 'ZERO_TRANSCRIPT',
        session_retention_days INTEGER NOT NULL DEFAULT 30 CHECK(session_retention_days >= 1),
        updated_at_utc TEXT NOT NULL,
        updated_by TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS TASK_STEP_RULES (
        step_id TEXT PRIMARY KEY REFERENCES TASK_STEPS(id) ON DELETE CASCADE,
        depends_on_step_id TEXT REFERENCES TASK_STEPS(id) ON DELETE SET NULL,
        requires_parent_confirmation INTEGER NOT NULL DEFAULT 0 CHECK(
            requires_parent_confirmation IN (0, 1)
        ),
        overdue_after_sec INTEGER NOT NULL DEFAULT 900 CHECK(overdue_after_sec >= 30),
        condition_type TEXT NOT NULL DEFAULT 'ALWAYS' CHECK(
            condition_type IN (
                'ALWAYS',
                'ARRIVAL_CONFIRMED',
                'PARENT_CONFIRMED',
                'PREREQUISITE_COMPLETED'
            )
        ),
        condition_value_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(condition_value_json)),
        updated_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS INTELLIGENCE_DECISIONS (
        id TEXT PRIMARY KEY,
        session_id TEXT REFERENCES SESSIONS(id) ON DELETE SET NULL,
        correlation_key TEXT NOT NULL,
        decision_kind TEXT NOT NULL,
        summary TEXT NOT NULL,
        explanation TEXT NOT NULL,
        evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
        signals_json TEXT NOT NULL CHECK(json_valid(signals_json)),
        outcome TEXT NOT NULL,
        created_at_utc TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_intel_decisions_created
        ON INTELLIGENCE_DECISIONS(created_at_utc DESC);
    CREATE INDEX IF NOT EXISTS idx_intel_decisions_session
        ON INTELLIGENCE_DECISIONS(session_id, created_at_utc DESC);

    CREATE TABLE IF NOT EXISTS HOUSEHOLD_EXCEPTIONS (
        id TEXT PRIMARY KEY,
        dedup_key TEXT NOT NULL UNIQUE,
        category TEXT NOT NULL CHECK(category IN ('ARRIVAL', 'ROUTINE', 'SYSTEM')),
        code TEXT NOT NULL,
        severity TEXT NOT NULL CHECK(severity IN ('INFO', 'WARNING', 'HIGH', 'CRITICAL')),
        session_id TEXT REFERENCES SESSIONS(id) ON DELETE SET NULL,
        entity_id TEXT,
        step_id TEXT,
        reason TEXT NOT NULL,
        evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
        recommended_action TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'OPEN' CHECK(
            status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')
        ),
        parent_notified INTEGER NOT NULL DEFAULT 0 CHECK(parent_notified IN (0, 1)),
        detected_at_utc TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL,
        resolved_at_utc TEXT,
        resolved_by TEXT,
        resolution_note TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_household_exceptions_status
        ON HOUSEHOLD_EXCEPTIONS(status, severity, updated_at_utc DESC);

    CREATE TABLE IF NOT EXISTS ORCHESTRATED_ACTIONS (
        id TEXT PRIMARY KEY,
        idempotency_key TEXT NOT NULL UNIQUE,
        action_type TEXT NOT NULL CHECK(
            action_type IN (
                'START_ROUTINE',
                'ISSUE_REMINDER',
                'REQUEST_PARENT_CONFIRMATION',
                'ESCALATE_UNCONFIRMED_ARRIVAL',
                'RECORD_DEVICE_FAILURE',
                'PAUSE_BLOCKED_ROUTINE',
                'RESUME_AFTER_RECOVERY'
            )
        ),
        trigger_condition TEXT NOT NULL,
        supporting_evidence_json TEXT NOT NULL CHECK(json_valid(supporting_evidence_json)),
        authorization_policy TEXT NOT NULL,
        session_id TEXT REFERENCES SESSIONS(id) ON DELETE SET NULL,
        step_id TEXT,
        exception_id TEXT REFERENCES HOUSEHOLD_EXCEPTIONS(id) ON DELETE SET NULL,
        status TEXT NOT NULL CHECK(
            status IN ('PENDING_APPROVAL', 'EXECUTED', 'FAILED', 'REJECTED', 'SUPERSEDED')
        ),
        failure_reason TEXT,
        created_at_utc TEXT NOT NULL,
        executed_at_utc TEXT,
        decided_by TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_orchestrated_actions_status
        ON ORCHESTRATED_ACTIONS(status, created_at_utc DESC);
    """


def _build_v10_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS SMART_DEVICES (
        id TEXT PRIMARY KEY,
        external_entity_id TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        room TEXT NOT NULL DEFAULT 'General',
        device_type TEXT NOT NULL CHECK(
            device_type IN ('LIGHT', 'SWITCH', 'PLUG', 'SENSOR', 'LOCK', 'CLIMATE', 'SCENE')
        ),
        provider TEXT NOT NULL CHECK(
            provider IN ('HOME_ASSISTANT', 'MATTER', 'SIMULATOR')
        ),
        capabilities_json TEXT NOT NULL CHECK(json_valid(capabilities_json)),
        online INTEGER NOT NULL DEFAULT 1 CHECK(online IN (0, 1)),
        power_state TEXT NOT NULL DEFAULT 'unknown',
        brightness_pct INTEGER CHECK(
            brightness_pct IS NULL OR (brightness_pct >= 0 AND brightness_pct <= 100)
        ),
        color_temp_kelvin INTEGER CHECK(
            color_temp_kelvin IS NULL OR (color_temp_kelvin >= 1800 AND color_temp_kelvin <= 6500)
        ),
        attributes_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(attributes_json)),
        parent_controllable INTEGER NOT NULL DEFAULT 1 CHECK(parent_controllable IN (0, 1)),
        caregiver_controllable INTEGER NOT NULL DEFAULT 0 CHECK(caregiver_controllable IN (0, 1)),
        automation_allowed INTEGER NOT NULL DEFAULT 1 CHECK(automation_allowed IN (0, 1)),
        manual_override_active INTEGER NOT NULL DEFAULT 0 CHECK(manual_override_active IN (0, 1)),
        manual_override_until_utc TEXT,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        last_error_code TEXT,
        last_error_detail TEXT,
        last_communicated_utc TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_smart_devices_room
        ON SMART_DEVICES(room, device_type);

    CREATE TABLE IF NOT EXISTS SMART_ROOM_PERMISSIONS (
        room TEXT PRIMARY KEY,
        automation_enabled INTEGER NOT NULL DEFAULT 1 CHECK(automation_enabled IN (0, 1)),
        caregiver_control_allowed INTEGER NOT NULL DEFAULT 0 CHECK(
            caregiver_control_allowed IN (0, 1)
        ),
        max_brightness_pct INTEGER NOT NULL DEFAULT 100 CHECK(
            max_brightness_pct >= 1 AND max_brightness_pct <= 100
        ),
        emergency_override_allowed INTEGER NOT NULL DEFAULT 1 CHECK(
            emergency_override_allowed IN (0, 1)
        ),
        updated_at_utc TEXT NOT NULL,
        updated_by TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS SMART_AUTOMATION_RULES (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        trigger_type TEXT NOT NULL CHECK(
            trigger_type IN (
                'CHILD_ARRIVAL',
                'NIGHT_ROUTINE',
                'EMERGENCY',
                'DEVICE_DISCONNECTED'
            )
        ),
        target_room TEXT,
        target_device_id TEXT REFERENCES SMART_DEVICES(id) ON DELETE CASCADE,
        action_payload_json TEXT NOT NULL CHECK(json_valid(action_payload_json)),
        enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
        respect_manual_override INTEGER NOT NULL DEFAULT 1 CHECK(
            respect_manual_override IN (0, 1)
        ),
        updated_at_utc TEXT NOT NULL,
        updated_by TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS SMART_DEVICE_EVENTS (
        id TEXT PRIMARY KEY,
        device_id TEXT NOT NULL REFERENCES SMART_DEVICES(id) ON DELETE CASCADE,
        event_type TEXT NOT NULL,
        source TEXT NOT NULL,
        summary TEXT NOT NULL,
        details_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(details_json)),
        outcome TEXT NOT NULL CHECK(outcome IN ('OK', 'DENIED', 'FAILED', 'SKIPPED')),
        created_at_utc TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_smart_device_events_created
        ON SMART_DEVICE_EVENTS(created_at_utc DESC, device_id);
    """


def _build_v11_sql() -> str:
    """Migration v11: Gmail verification, history sync, incoming events & notification log."""
    return """
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN id TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN account_email TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN encrypted_access_token TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN encrypted_refresh_token TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN token_expiry TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN granted_scopes TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN last_history_id TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN connection_status TEXT;
    ALTER TABLE GMAIL_CONNECTIONS ADD COLUMN connected_at TEXT;

    UPDATE GMAIL_CONNECTIONS
    SET id = COALESCE(id, account_id),
        granted_scopes = COALESCE(granted_scopes, granted_scope),
        token_expiry = COALESCE(token_expiry, token_expires_at_utc),
        connection_status = COALESCE(connection_status, status),
        account_email = COALESCE(account_email, account_hint)
    WHERE id IS NULL;

    CREATE TABLE IF NOT EXISTS GMAIL_PROCESSED_MESSAGES (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        gmail_message_id TEXT NOT NULL,
        rfc_message_id TEXT,
        sender TEXT NOT NULL,
        recipient TEXT NOT NULL,
        subject TEXT NOT NULL,
        received_at TEXT NOT NULL,
        sender_verified INTEGER NOT NULL CHECK(sender_verified IN (0, 1)),
        processing_status TEXT NOT NULL CHECK(
            processing_status IN (
                'ACCEPTED',
                'IGNORED_UNTRUSTED_SENDER',
                'DUPLICATE_SKIPPED',
                'INVALID_METADATA'
            )
        ),
        urgency_level TEXT NOT NULL CHECK(urgency_level IN ('LOW', 'NORMAL', 'HIGH', 'CRITICAL')),
        event_id TEXT NOT NULL UNIQUE,
        processed_at TEXT NOT NULL
    );

    CREATE UNIQUE INDEX IF NOT EXISTS idx_gmail_processed_unique_msg
        ON GMAIL_PROCESSED_MESSAGES(account_id, gmail_message_id);

    CREATE INDEX IF NOT EXISTS idx_gmail_processed_recent
        ON GMAIL_PROCESSED_MESSAGES(account_id, processed_at DESC);

    CREATE TABLE IF NOT EXISTS GMAIL_NOTIFICATION_LOG (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        notification_type TEXT NOT NULL,
        dedup_key TEXT NOT NULL,
        recipient TEXT NOT NULL,
        sender_email TEXT NOT NULL,
        subject TEXT NOT NULL,
        rfc_message_id TEXT NOT NULL,
        gmail_message_id TEXT,
        delivery_status TEXT NOT NULL CHECK(
            delivery_status IN ('SENT', 'FAILED', 'SKIPPED_DUPLICATE', 'RATE_LIMITED')
        ),
        attempt_count INTEGER NOT NULL DEFAULT 1,
        error_code TEXT,
        error_detail TEXT,
        sent_at TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_gmail_notifications_recent
        ON GMAIL_NOTIFICATION_LOG(account_id, sent_at DESC);

    CREATE TABLE IF NOT EXISTS GMAIL_TRUSTED_SENDERS (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        email_address TEXT NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        can_send_incoming INTEGER NOT NULL DEFAULT 1 CHECK(can_send_incoming IN (0, 1)),
        can_receive_notifications INTEGER NOT NULL DEFAULT 1 CHECK(
            can_receive_notifications IN (0, 1)
        ),
        added_by TEXT NOT NULL,
        created_at_utc TEXT NOT NULL
    );

    CREATE UNIQUE INDEX IF NOT EXISTS idx_gmail_trusted_unique
        ON GMAIL_TRUSTED_SENDERS(account_id, email_address);
    """


def _build_v12_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS INTEL_EXTRACTED_ITEMS (
        id TEXT PRIMARY KEY,
        dedup_fingerprint TEXT NOT NULL UNIQUE,
        source_type TEXT NOT NULL CHECK(
            source_type IN ('GMAIL', 'MANUAL', 'TASK', 'HOUSEHOLD', 'HOME_ASSISTANT')
        ),
        source_reference TEXT NOT NULL,
        gmail_message_id TEXT,
        sender TEXT,
        sender_verified INTEGER NOT NULL DEFAULT 0 CHECK(sender_verified IN (0, 1)),
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        record_type TEXT NOT NULL CHECK(
            record_type IN (
                'BIRTHDAY',
                'DEADLINE',
                'APPOINTMENT',
                'EVENT',
                'PAYMENT_DUE',
                'RENEWAL',
                'TASK',
                'REMINDER'
            )
        ),
        event_category TEXT NOT NULL,
        event_date_local TEXT,
        event_time_local TEXT,
        deadline_local TEXT,
        date_uncertain INTEGER NOT NULL DEFAULT 0 CHECK(date_uncertain IN (0, 1)),
        ambiguity_reason TEXT,
        priority TEXT NOT NULL DEFAULT 'NORMAL' CHECK(
            priority IN ('LOW', 'NORMAL', 'HIGH', 'CRITICAL')
        ),
        confidence REAL NOT NULL DEFAULT 0.5,
        verification_status TEXT NOT NULL DEFAULT 'PENDING_CONFIRMATION' CHECK(
            verification_status IN (
                'PENDING_CONFIRMATION',
                'CONFIRMED',
                'REJECTED',
                'CONVERTED'
            )
        ),
        converted_target_type TEXT,
        converted_target_id TEXT,
        created_at_utc TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL,
        reviewed_at_utc TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_intel_items_status_date
        ON INTEL_EXTRACTED_ITEMS(verification_status, event_date_local, deadline_local);

    CREATE TABLE IF NOT EXISTS INTEL_REMINDER_PREFERENCES (
        account_id TEXT PRIMARY KEY REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        deadline_lead_hours INTEGER NOT NULL DEFAULT 24 CHECK(
            deadline_lead_hours BETWEEN 1 AND 336
        ),
        birthday_lead_days INTEGER NOT NULL DEFAULT 7 CHECK(birthday_lead_days BETWEEN 1 AND 60),
        appointment_lead_hours INTEGER NOT NULL DEFAULT 12 CHECK(
            appointment_lead_hours BETWEEN 1 AND 168
        ),
        overdue_alerts_enabled INTEGER NOT NULL DEFAULT 1 CHECK(overdue_alerts_enabled IN (0, 1)),
        birthday_prep_suggestions_enabled INTEGER NOT NULL DEFAULT 1 CHECK(
            birthday_prep_suggestions_enabled IN (0, 1)
        ),
        email_notifications_enabled INTEGER NOT NULL DEFAULT 0 CHECK(
            email_notifications_enabled IN (0, 1)
        ),
        quiet_hours_start_hhmm TEXT NOT NULL DEFAULT '21:30',
        quiet_hours_end_hhmm TEXT NOT NULL DEFAULT '07:00',
        updated_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS INTEL_NOTIFICATION_DEDUP (
        dedup_key TEXT PRIMARY KEY,
        category TEXT NOT NULL,
        reference_id TEXT NOT NULL,
        channel TEXT NOT NULL,
        dispatched_at_utc TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_intel_notif_dedup_time
        ON INTEL_NOTIFICATION_DEDUP(dispatched_at_utc DESC);
    """


def _build_v13_sql() -> str:
    """Extend tasks, important dates, and extracted items for Life Planner."""
    return """
    ALTER TABLE HOUSEHOLD_CHORES ADD COLUMN description TEXT;
    ALTER TABLE HOUSEHOLD_CHORES ADD COLUMN priority TEXT NOT NULL DEFAULT 'NORMAL' CHECK(
        priority IN ('LOW', 'NORMAL', 'HIGH', 'CRITICAL')
    );
    ALTER TABLE HOUSEHOLD_CHORES ADD COLUMN category TEXT NOT NULL DEFAULT 'HOUSEHOLD';
    ALTER TABLE HOUSEHOLD_CHORES ADD COLUMN task_audience TEXT NOT NULL DEFAULT 'ADULT' CHECK(
        task_audience IN ('ADULT', 'KID')
    );
    ALTER TABLE HOUSEHOLD_CHORES ADD COLUMN source_type TEXT NOT NULL DEFAULT 'MANUAL';
    ALTER TABLE HOUSEHOLD_CHORES ADD COLUMN source_reference TEXT;

    ALTER TABLE IMPORTANT_DATES ADD COLUMN event_time_local TEXT;
    ALTER TABLE IMPORTANT_DATES ADD COLUMN location TEXT;
    ALTER TABLE IMPORTANT_DATES ADD COLUMN description TEXT;
    ALTER TABLE IMPORTANT_DATES ADD COLUMN source_type TEXT NOT NULL DEFAULT 'MANUAL';
    ALTER TABLE IMPORTANT_DATES ADD COLUMN source_reference TEXT;

    ALTER TABLE INTEL_EXTRACTED_ITEMS ADD COLUMN original_subject TEXT;
    ALTER TABLE INTEL_EXTRACTED_ITEMS ADD COLUMN location TEXT;
    """


def _build_v14_sql() -> str:
    """Create Home Assistant automation rules, verification executions, and safety acks."""
    return """
    CREATE TABLE IF NOT EXISTS HA_AUTOMATION_RULES (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        purpose TEXT NOT NULL DEFAULT 'ROOM_COMFORT',
        trigger_type TEXT NOT NULL CHECK(
            trigger_type IN (
                'ARRIVAL_CONFIRMED',
                'BEDTIME',
                'DEPARTURE',
                'ROOM_TEMP_HIGH',
                'ROOM_TEMP_LOW',
                'SCHEDULED',
                'MANUAL'
            )
        ),
        target_entity_id TEXT NOT NULL,
        target_room TEXT NOT NULL DEFAULT 'Home',
        action_domain TEXT NOT NULL CHECK(
            action_domain IN ('climate', 'light', 'switch', 'lock', 'notification')
        ),
        action_name TEXT NOT NULL,
        action_params_json TEXT NOT NULL DEFAULT '{}',
        conditions_json TEXT NOT NULL DEFAULT '{}',
        enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
        require_parent_auth INTEGER NOT NULL DEFAULT 1 CHECK(require_parent_auth IN (0, 1)),
        cooldown_seconds INTEGER NOT NULL DEFAULT 300 CHECK(
            cooldown_seconds BETWEEN 30 AND 86400
        ),
        notify_on_execution INTEGER NOT NULL DEFAULT 1 CHECK(notify_on_execution IN (0, 1)),
        notify_on_failure INTEGER NOT NULL DEFAULT 1 CHECK(notify_on_failure IN (0, 1)),
        verification_method TEXT NOT NULL DEFAULT 'HA_STATE_READBACK',
        last_executed_at_utc TEXT,
        last_outcome TEXT CHECK(
            last_outcome IS NULL OR last_outcome IN (
                'COMMAND_ACCEPTED',
                'STATE_CHANGED',
                'STATE_VERIFIED',
                'VERIFICATION_FAILED',
                'VERIFICATION_UNAVAILABLE',
                'SKIPPED_COOLDOWN',
                'SKIPPED_SCHEDULE',
                'SKIPPED_UNAVAILABLE',
                'SKIPPED_POLICY',
                'FAILED'
            )
        ),
        last_error_detail TEXT,
        updated_at_utc TEXT NOT NULL,
        updated_by TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS HA_AUTOMATION_EXECUTIONS (
        id TEXT PRIMARY KEY,
        rule_id TEXT REFERENCES HA_AUTOMATION_RULES(id) ON DELETE SET NULL,
        trigger_source TEXT NOT NULL,
        target_entity_id TEXT NOT NULL,
        action_domain TEXT NOT NULL,
        action_name TEXT NOT NULL,
        params_json TEXT NOT NULL DEFAULT '{}',
        verification_stage TEXT NOT NULL CHECK(
            verification_stage IN (
                'COMMAND_ACCEPTED',
                'STATE_CHANGED',
                'STATE_VERIFIED',
                'VERIFICATION_FAILED',
                'VERIFICATION_UNAVAILABLE',
                'SKIPPED',
                'FAILED'
            )
        ),
        verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0, 1)),
        detail TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        executed_at_utc TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_ha_auto_exec_time
        ON HA_AUTOMATION_EXECUTIONS(executed_at_utc DESC);
    CREATE INDEX IF NOT EXISTS idx_ha_auto_exec_rule
        ON HA_AUTOMATION_EXECUTIONS(rule_id, executed_at_utc DESC);

    CREATE TABLE IF NOT EXISTS HA_SAFETY_ACKNOWLEDGEMENTS (
        alert_key TEXT PRIMARY KEY,
        entity_id TEXT NOT NULL,
        alert_code TEXT NOT NULL,
        severity TEXT NOT NULL CHECK(severity IN ('INFO', 'WARNING', 'HIGH', 'CRITICAL')),
        status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'ACKNOWLEDGED', 'RESOLVED')),
        acknowledged_by TEXT,
        acknowledged_at_utc TEXT,
        note TEXT,
        updated_at_utc TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_ha_safety_ack_status
        ON HA_SAFETY_ACKNOWLEDGEMENTS(status, updated_at_utc DESC);
    """


def _build_v15_sql() -> str:
    """Expand HA automation execution lifecycle stages cleanly while preserving history."""
    return """
    CREATE TABLE HA_AUTOMATION_RULES_V15 (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        purpose TEXT NOT NULL DEFAULT 'ROOM_COMFORT',
        trigger_type TEXT NOT NULL CHECK(
            trigger_type IN (
                'ARRIVAL_CONFIRMED',
                'BEDTIME',
                'DEPARTURE',
                'ROOM_TEMP_HIGH',
                'ROOM_TEMP_LOW',
                'SCHEDULED',
                'MANUAL'
            )
        ),
        target_entity_id TEXT NOT NULL,
        target_room TEXT NOT NULL DEFAULT 'Home',
        action_domain TEXT NOT NULL CHECK(
            action_domain IN ('climate', 'light', 'switch', 'lock', 'notification')
        ),
        action_name TEXT NOT NULL,
        action_params_json TEXT NOT NULL DEFAULT '{}',
        conditions_json TEXT NOT NULL DEFAULT '{}',
        enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
        require_parent_auth INTEGER NOT NULL DEFAULT 1 CHECK(require_parent_auth IN (0, 1)),
        cooldown_seconds INTEGER NOT NULL DEFAULT 300 CHECK(
            cooldown_seconds BETWEEN 30 AND 86400
        ),
        notify_on_execution INTEGER NOT NULL DEFAULT 1 CHECK(notify_on_execution IN (0, 1)),
        notify_on_failure INTEGER NOT NULL DEFAULT 1 CHECK(notify_on_failure IN (0, 1)),
        verification_method TEXT NOT NULL DEFAULT 'HA_STATE_READBACK',
        last_executed_at_utc TEXT,
        last_outcome TEXT CHECK(
            last_outcome IS NULL OR last_outcome IN (
                'COMMAND_ACCEPTED',
                'EXECUTION_STARTED',
                'EXECUTION_COMPLETED',
                'STATE_CHANGED',
                'STATE_VERIFIED',
                'VERIFICATION_FAILED',
                'VERIFICATION_UNAVAILABLE',
                'EXECUTION_FAILED',
                'SKIPPED_COOLDOWN',
                'SKIPPED_SCHEDULE',
                'SKIPPED_UNAVAILABLE',
                'SKIPPED_POLICY',
                'FAILED'
            )
        ),
        last_error_detail TEXT,
        updated_at_utc TEXT NOT NULL,
        updated_by TEXT NOT NULL
    );
    INSERT INTO HA_AUTOMATION_RULES_V15 SELECT * FROM HA_AUTOMATION_RULES;

    CREATE TABLE HA_AUTOMATION_EXECUTIONS_V15 (
        id TEXT PRIMARY KEY,
        rule_id TEXT REFERENCES HA_AUTOMATION_RULES_V15(id) ON DELETE SET NULL,
        trigger_source TEXT NOT NULL,
        target_entity_id TEXT NOT NULL,
        action_domain TEXT NOT NULL,
        action_name TEXT NOT NULL,
        params_json TEXT NOT NULL DEFAULT '{}',
        verification_stage TEXT NOT NULL CHECK(
            verification_stage IN (
                'COMMAND_ACCEPTED',
                'EXECUTION_STARTED',
                'EXECUTION_COMPLETED',
                'STATE_CHANGED',
                'STATE_VERIFIED',
                'VERIFICATION_FAILED',
                'VERIFICATION_UNAVAILABLE',
                'EXECUTION_FAILED',
                'SKIPPED',
                'FAILED'
            )
        ),
        verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0, 1)),
        detail TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        executed_at_utc TEXT NOT NULL
    );
    INSERT INTO HA_AUTOMATION_EXECUTIONS_V15 SELECT * FROM HA_AUTOMATION_EXECUTIONS;

    DROP TABLE HA_AUTOMATION_EXECUTIONS;
    DROP TABLE HA_AUTOMATION_RULES;

    ALTER TABLE HA_AUTOMATION_RULES_V15 RENAME TO HA_AUTOMATION_RULES;
    ALTER TABLE HA_AUTOMATION_EXECUTIONS_V15 RENAME TO HA_AUTOMATION_EXECUTIONS;

    CREATE INDEX IF NOT EXISTS idx_ha_auto_exec_time
        ON HA_AUTOMATION_EXECUTIONS(executed_at_utc DESC);
    CREATE INDEX IF NOT EXISTS idx_ha_auto_exec_rule
        ON HA_AUTOMATION_EXECUTIONS(rule_id, executed_at_utc DESC);
    """


def _build_v16_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS AUTH_SESSIONS (
        session_id_hash TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES PARENT_ACCOUNTS(id) ON DELETE CASCADE,
        username TEXT NOT NULL,
        role TEXT NOT NULL,
        csrf_token TEXT NOT NULL,
        created_at_epoch_sec REAL NOT NULL,
        last_seen_at_epoch_sec REAL NOT NULL,
        step_up_at_epoch_sec REAL,
        totp_enrollment_pending INTEGER NOT NULL DEFAULT 0 CHECK(
            totp_enrollment_pending IN (0, 1)
        )
    );
    CREATE INDEX IF NOT EXISTS idx_auth_sessions_account
        ON AUTH_SESSIONS(account_id);
    """


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="0001_core_schema_and_triggers",
        sql=_build_v1_sql(),
    ),
    Migration(
        version=2,
        name="0002_privacy_policy_delete_guard",
        sql=_build_v2_sql(),
    ),
    Migration(
        version=3,
        name="0003_privacy_cleanup_state_guard",
        sql=_build_v3_sql(),
    ),
    Migration(
        version=4,
        name="0004_system_state_strict_guards",
        sql=_build_v4_sql(),
    ),
    Migration(
        version=5,
        name="0005_parent_totp_requirement",
        sql=_build_v5_sql(),
    ),
    Migration(
        version=6,
        name="0006_gmail_oauth_and_proposed_weekly_tasks",
        sql=_build_v6_sql(),
    ),
    Migration(
        version=7,
        name="0007_household_platform_domains",
        sql=_build_v7_sql(),
    ),
    Migration(
        version=8,
        name="0008_occurrence_based_task_lifecycle",
        sql=_build_v8_sql(),
    ),
    Migration(
        version=9,
        name="0009_contextual_intelligence_and_policies",
        sql=_build_v9_sql(),
    ),
    Migration(
        version=10,
        name="0010_smart_home_devices_and_automation",
        sql=_build_v10_sql(),
    ),
    Migration(
        version=11,
        name="0011_gmail_exact_flows_and_notifications",
        sql=_build_v11_sql(),
    ),
    Migration(
        version=12,
        name="0012_unified_intelligence_hub",
        sql=_build_v12_sql(),
    ),
    Migration(
        version=13,
        name="0013_life_planner_extensions",
        sql=_build_v13_sql(),
    ),
    Migration(
        version=14,
        name="0014_smart_home_intelligence_workflows",
        sql=_build_v14_sql(),
    ),
    Migration(
        version=15,
        name="0015_execution_lifecycle_stages",
        sql=_build_v15_sql(),
    ),
    Migration(
        version=16,
        name="0016_persistent_auth_sessions",
        sql=_build_v16_sql(),
    ),
)

LATEST_SCHEMA_VERSION: int = MIGRATIONS[-1].version


def _split_sql_statements(script: str) -> list[str]:
    """Split DDL script into SQL statements while preserving BEGIN...END trigger blocks."""
    statements: list[str] = []
    buffer: list[str] = []
    in_trigger_body = False
    for raw_line in script.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buffer.append(raw_line)
        upper = stripped.upper()
        if upper == "BEGIN":
            in_trigger_body = True
        elif in_trigger_body and upper == "END;":
            statements.append("\n".join(buffer))
            buffer.clear()
            in_trigger_body = False
        elif not in_trigger_body and stripped.endswith(";"):
            statements.append("\n".join(buffer))
            buffer.clear()
    leftover = "\n".join(buffer).strip()
    if leftover:
        statements.append(leftover)
    return statements


def get_schema_version(conn: SqlCipherConnection) -> int:
    """Return highest applied schema migration version, or 0 if uninitialized."""
    tbl = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations';"
    ).fetchone()
    if tbl is None:
        return 0
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations;").fetchone()
    return int(row[0]) if row else 0


def apply_migrations(conn: SqlCipherConnection) -> int:
    """Apply all pending forward-only migrations and verify checksum immutability."""
    logger = logging.getLogger("homeguard")
    conn.execute("BEGIN IMMEDIATE;")
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                checksum_sha256 TEXT NOT NULL,
                applied_at_utc TEXT NOT NULL
            );
            """
        )
        applied_rows = conn.execute(
            "SELECT version, checksum_sha256 FROM schema_migrations ORDER BY version ASC;"
        ).fetchall()
        applied: dict[int, str] = {int(r[0]): str(r[1]) for r in applied_rows}

        for migration in MIGRATIONS:
            expected_checksum = migration.checksum_sha256
            if migration.version in applied:
                if applied[migration.version] != expected_checksum:
                    raise MigrationError(
                        f"Migration v{migration.version} ({migration.name}) checksum mismatch.",
                        error_code="MIGRATION_CHECKSUM_MISMATCH",
                    )
                continue

            for stmt in _split_sql_statements(migration.sql):
                conn.execute(stmt)

            conn.execute(
                """
                INSERT INTO schema_migrations (version, name, checksum_sha256, applied_at_utc)
                VALUES (?, ?, ?, ?);
                """,
                (
                    migration.version,
                    migration.name,
                    expected_checksum,
                    datetime.now(tz=UTC).isoformat(),
                ),
            )
            log_diagnostic(
                logger,
                logging.INFO,
                "db_migration_applied",
                fields={
                    "schema_version": migration.version,
                    "outcome": "succeeded",
                },
            )
        conn.execute("COMMIT;")
    except Exception as exc:
        if conn.in_transaction:
            with suppress(Exception):
                conn.execute("ROLLBACK;")
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError(
            f"Failed applying database migrations: {exc}",
            error_code="MIGRATION_EXECUTION_FAILED",
        ) from exc

    return get_schema_version(conn)
