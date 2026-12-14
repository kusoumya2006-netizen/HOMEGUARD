"""Regression tests for SQLCipher concurrency, os_unix deadlock prevention, & API responsiveness."""

from __future__ import annotations

import concurrent.futures
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode, Role, VerificationStatus
from homeguard.persistence import (
    AuthRepository,
    BackupBusyError,
    DemoTaskSpec,
    DevLocalKeyProvider,
    PersistenceError,
    PrimaryWriterCoordinator,
    SessionRepository,
    apply_migrations,
    open_encrypted_connection,
    run_wal_checkpoint,
)
from homeguard.persistence.keys import KEY_BYTES
from homeguard.security.passwords import hash_password


def _build_dev_settings(data_dir: Path) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=data_dir,
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
    )


def _login_parent(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "parent", "password": "DevPassword123!"},
    )
    assert resp.status_code == 200
    csrf = resp.json()["csrf_token"]
    return {"X-CSRF-Token": str(csrf)}


def _setup_seeded_db(
    tmp_path: Path,
) -> tuple[Path, DevLocalKeyProvider, PrimaryWriterCoordinator, SessionRepository, AuthRepository]:
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    for folder in (data_dir, state_dir):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
    db_path = data_dir / "homeguard.db"
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        metadata_state_dir=state_dir,
    )
    writer = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()
    sess_repo = SessionRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    auth_repo = AuthRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    auth_repo.create_account(
        username="parent",
        argon2_hash=hash_password("DevPassword123!"),
        role=Role.ADMIN_PARENT,
        account_id="parent-1",
    )
    sess_repo.ensure_demo_routine(
        [
            DemoTaskSpec("step-1", 1, "Backpack", "Put backpack away."),
            DemoTaskSpec("step-2", 2, "Wash hands", "Wash your hands."),
            DemoTaskSpec("step-3", 3, "Drink water", "Drink some water."),
        ]
    )
    return db_path, provider, writer, sess_repo, auth_repo


def test_repro_concurrent_open_close_wal_readers_and_writers_no_deadlock(
    tmp_path: Path,
) -> None:
    """Reproduce the exact concurrent open/close + WAL close path without deadlocking."""
    db_path = tmp_path / "repro_conc.db"
    key = b"\x22" * KEY_BYTES
    init_conn = open_encrypted_connection(db_path, key)
    try:
        init_conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, v INT);")
        init_conn.execute("INSERT INTO items (v) VALUES (1);")
        init_conn.commit()
    finally:
        init_conn.close()

    stop = threading.Event()
    errors: list[BaseException] = []
    counts = [0, 0, 0, 0, 0]

    def _writer(idx: int) -> None:
        try:
            while not stop.is_set():
                conn = open_encrypted_connection(db_path, key, readonly=False)
                try:
                    conn.execute("BEGIN IMMEDIATE;")
                    conn.execute("INSERT INTO items (v) VALUES (?);", (counts[idx],))
                    conn.commit()
                finally:
                    conn.close()
                counts[idx] += 1
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def _reader(idx: int) -> None:
        try:
            while not stop.is_set():
                conn = open_encrypted_connection(db_path, key, readonly=True)
                try:
                    row = conn.execute("SELECT count(*) FROM items;").fetchone()
                    assert row is not None and int(row[0]) >= 1
                finally:
                    conn.close()
                counts[idx] += 1
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [
        threading.Thread(target=_writer, args=(0,), daemon=True),
        threading.Thread(target=_reader, args=(1,), daemon=True),
        threading.Thread(target=_reader, args=(2,), daemon=True),
        threading.Thread(target=_reader, args=(3,), daemon=True),
        threading.Thread(target=_reader, args=(4,), daemon=True),
    ]
    for t in threads:
        t.start()
    time.sleep(1.0)
    stop.set()
    for t in threads:
        t.join(timeout=3.0)
        assert not t.is_alive(), "SQLCipher thread deadlocked during concurrent open/close."
    assert errors == []
    assert all(c > 0 for c in counts)


def test_concurrent_routine_reads_writes_and_audit_writes(tmp_path: Path) -> None:
    """Tests #1 & #2: Concurrent routine CRUD + reads + audit appends stay consistent."""
    _db, _prov, _writer, sess_repo, auth_repo = _setup_seeded_db(tmp_path)

    def _write_step(i: int) -> str:
        step = sess_repo.upsert_routine_step(
            routine_id="routine-demo-arrival",
            step_id=f"step-extra-{i}",
            step_order=10 + i,
            title=f"Extra step {i}",
            prompt_template=f"Complete extra step {i}.",
            verification_mode=VerificationStatus.PARENT_VERIFIED,
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        return step.id

    def _read_routines(_i: int) -> int:
        routines = sess_repo.list_routines()
        return len(routines[0][1])

    def _append_audit(i: int) -> None:
        auth_repo.append_audit_log(
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
            source_ip="127.0.0.1",
            action="ROUTINE_CONCURRENCY_CHECK",
            target_id=f"target-{i}",
            before_state={},
            after_state={"seq": i},
            outcome="OK",
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures: list[concurrent.futures.Future[object]] = []
        for idx in range(12):
            futures.append(pool.submit(_write_step, idx))
            futures.append(pool.submit(_read_routines, idx))
            futures.append(pool.submit(_append_audit, idx))
        for fut in futures:
            fut.result(timeout=10.0)

    routines = sess_repo.list_routines()
    assert len(routines[0][1]) == 15
    audits = auth_repo.list_audit_logs(limit=100)
    upsert_audits = [a for a in audits if a.action == "ROUTINE_STEP_UPSERT"]
    conc_audits = [a for a in audits if a.action == "ROUTINE_CONCURRENCY_CHECK"]
    assert len(upsert_audits) == 12
    assert len(conc_audits) == 12


def test_connection_cleanup_rollback_and_thread_affinity_enforcement(tmp_path: Path) -> None:
    """Tests #4, #5, & #7: Exception cleanup, rollback, idempotent close, & thread affinity."""
    db_path, provider, _writer, sess_repo, auth_repo = _setup_seeded_db(tmp_path)
    dek = provider.get_primary_dek()

    # 1. Context-manager exception rolls back active TX and closes connection idempotently.
    conn_ref = None
    with (
        pytest.raises(RuntimeError, match="forced failure"),
        open_encrypted_connection(db_path, dek) as conn,
    ):
        conn_ref = conn
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            "INSERT INTO ROUTINES VALUES "
            "('r-rollback', 'child-demo-1', 'Never', 127, '15:00', '20:00', '20:30', 1);"
        )
        raise RuntimeError("forced failure")
    assert conn_ref is not None
    assert not conn_ref.in_transaction
    conn_ref.close()  # idempotent
    assert all(r.id != "r-rollback" for r, _ in sess_repo.list_routines())

    # 2. Cross-thread connection access fails closed with DB_THREAD_AFFINITY_VIOLATION.
    owner_conn = open_encrypted_connection(db_path, dek)
    try:
        cross_err: list[PersistenceError] = []

        def _touch_from_other_thread() -> None:
            try:
                owner_conn.execute("SELECT 1;")
            except PersistenceError as exc:
                cross_err.append(exc)

        t = threading.Thread(target=_touch_from_other_thread)
        t.start()
        t.join(timeout=5.0)
        assert len(cross_err) == 1
        assert cross_err[0].error_code == "DB_THREAD_AFFINITY_VIOLATION"
    finally:
        owner_conn.close()

    # 3. Repository exception inside transaction rolls back cleanly.
    orig_commit = sess_repo._commit_fn
    try:
        sess_repo._commit_fn = lambda _c, _op: (_ for _ in ()).throw(RuntimeError("boom"))
        with pytest.raises(PersistenceError):
            sess_repo.upsert_routine_step(
                routine_id="routine-demo-arrival",
                step_id="step-aborted",
                step_order=99,
                title="Should roll back",
                prompt_template="Should not persist.",
                verification_mode=VerificationStatus.PARENT_VERIFIED,
            )
    finally:
        sess_repo._commit_fn = orig_commit

    persisted_steps = sess_repo.get_routine_steps("routine-demo-arrival")
    assert all(st.id != "step-aborted" for st in persisted_steps)
    assert all(a.target_id != "step-aborted" for a in auth_repo.list_audit_logs(limit=100))

    # 4. Repeated open/close cycles complete cleanly.
    for _ in range(40):
        c = open_encrypted_connection(db_path, dek, readonly=True)
        try:
            assert c.execute("SELECT count(*) FROM TASK_STEPS;").fetchone() == (3,)
        finally:
            c.close()


def test_wal_checkpoint_under_concurrent_activity(tmp_path: Path) -> None:
    """Test #6: WAL checkpoint completes alongside active readers and writers."""
    db_path, provider, writer, sess_repo, _auth = _setup_seeded_db(tmp_path)
    dek = provider.get_primary_dek()
    stop = threading.Event()
    errors: list[BaseException] = []

    def _reader() -> None:
        try:
            while not stop.is_set():
                assert len(sess_repo.get_routine_steps("routine-demo-arrival")) == 3
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def _checkpointer() -> None:
        try:
            for _ in range(10):
                with writer.acquire(timeout_sec=5.0):
                    conn = open_encrypted_connection(db_path, dek)
                    try:
                        res = run_wal_checkpoint(conn, mode="PASSIVE")
                        assert res.busy in (0, 1)
                    finally:
                        conn.close()
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t_read = threading.Thread(target=_reader, daemon=True)
    t_ckpt = threading.Thread(target=_checkpointer, daemon=True)
    t_read.start()
    t_ckpt.start()
    t_ckpt.join(timeout=10.0)
    stop.set()
    t_read.join(timeout=5.0)
    assert not t_ckpt.is_alive()
    assert not t_read.is_alive()
    assert errors == []


def test_routine_upsert_immediate_read_readyz_and_lock_timeout_via_api(
    tmp_path: Path,
) -> None:
    """Tests #3, #8, #9, & #10: Immediate read, /readyz under contention, 503 timeout, shutdown."""
    settings = _build_dev_settings(tmp_path / "app_data")
    fast_writer = PrimaryWriterCoordinator()
    app = create_app(settings, writer_coordinator=fast_writer)

    with TestClient(app) as client:
        headers = _login_parent(client)

        # Add 4th routine step and immediately verify via /routines + /sessions/active.
        add_resp = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-4-lunchbox",
                "step_order": 4,
                "title": "Wash lunchbox",
                "prompt_template": "Wash your lunchbox.",
                "verification_mode": "PARENT_VERIFIED",
                "is_blocking": False,
                "reminder_interval_sec": 180,
                "max_reminders": 3,
            },
        )
        assert add_resp.status_code == 200
        routines_resp = client.get("/api/v1/routines", headers=headers)
        assert routines_resp.status_code == 200
        step_ids = [s["id"] for s in routines_resp.json()[0]["steps"]]
        assert "step-4-lunchbox" in step_ids

        # Simulate write-lock contention via short-timeout writer acquire check & HTTP 503 response.
        held = threading.Event()
        release = threading.Event()

        def _hold_writer() -> None:
            with fast_writer.acquire(timeout_sec=5.0):
                held.set()
                release.wait(timeout=5.0)

        holder = threading.Thread(target=_hold_writer, daemon=True)
        holder.start()
        assert held.wait(timeout=2.0)
        try:
            # /healthz and /readyz MUST stay responsive immediately while writer lock is held.
            t0 = time.monotonic()
            assert client.get("/healthz").status_code == 200
            assert client.get("/readyz").status_code == 200
            assert (time.monotonic() - t0) < 0.5

            # Verify direct lock contention times out cleanly with BackupBusyError (controlled).
            with pytest.raises(BackupBusyError), fast_writer.acquire(timeout_sec=0.05):
                pass
        finally:
            release.set()
            holder.join(timeout=5.0)

        # Even if writer raises BackupBusyError during endpoint execution, HTTP 503 is returned.
        orig_acquire = fast_writer.acquire
        try:
            def _busy_acquire(*, timeout_sec: float = 5.0):  # type: ignore[no-untyped-def]
                raise BackupBusyError(f"Simulated lock timeout ({timeout_sec}s)")

            fast_writer.acquire = _busy_acquire  # type: ignore[method-assign]
            busy_resp = client.post(
                "/api/v1/routines/routine-demo-arrival/steps",
                headers=headers,
                json={
                    "step_id": "step-busy",
                    "step_order": 5,
                    "title": "Blocked step",
                    "prompt_template": "Blocked.",
                    "verification_mode": "PARENT_VERIFIED",
                },
            )
            assert busy_resp.status_code == 503
            assert "BACKUP_ABORTED_BUSY" in busy_resp.json()["detail"]
        finally:
            fast_writer.acquire = orig_acquire  # type: ignore[method-assign]

    assert app.state.runtime.shutting_down is True
    assert app.state.runtime.ready is False


def test_arrival_3_steps_add_4th_step_and_restart_persistence(tmp_path: Path) -> None:
    """Tests #11 & #12: Arrival -> 3 completions -> add 4th step -> restart -> history intact."""
    data_dir = tmp_path / "persist_data"
    settings = _build_dev_settings(data_dir)
    app1 = create_app(settings)

    with TestClient(app1) as client1:
        headers = _login_parent(client1)
        door_resp = client1.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "ext-conc-1",
                "sequence_no": 1,
            },
        )
        assert door_resp.status_code == 200
        snap1 = client1.get("/api/v1/sessions/active", headers=headers)
        assert snap1.status_code == 200
        session_id = snap1.json()["session_id"]
        assert session_id is not None

        confirm_resp = client1.post(
            f"/api/v1/sessions/{session_id}/confirm-arrival",
            headers=headers,
            json={},
        )
        assert confirm_resp.status_code == 200
        assert confirm_resp.json()["arrival_status"] == "PARENT_CONFIRMED"

        initial_step_ids = [s["step_id"] for s in snap1.json()["steps"][:3]]
        assert len(initial_step_ids) == 3
        for step_id in initial_step_ids:
            ov = client1.post(
                f"/api/v1/sessions/{session_id}/steps/{step_id}/override",
                headers=headers,
                json={"verification_status": "PARENT_VERIFIED", "reason": "verified"},
            )
            assert ov.status_code == 200

        add_step = client1.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-6-homework",
                "step_order": 6,
                "title": "Pack homework folder",
                "prompt_template": "Put homework in folder.",
                "verification_mode": "PARENT_VERIFIED",
            },
        )
        assert add_step.status_code == 200

    # Restart app against the exact same persistent database directory.
    app2 = create_app(settings)
    with TestClient(app2) as client2:
        headers2 = _login_parent(client2)
        assert client2.get("/readyz").status_code == 200

        snap = client2.get("/api/v1/sessions/active", headers=headers2)
        assert snap.status_code == 200
        snap_data = snap.json()
        assert snap_data["arrival_status"] == "PARENT_CONFIRMED"
        completed_steps = [
            s for s in snap_data["steps"] if s["verification_status"] == "PARENT_VERIFIED"
        ]
        assert len(completed_steps) == 3

        routines = client2.get("/api/v1/routines", headers=headers2)
        assert routines.status_code == 200
        step_ids = [s["id"] for s in routines.json()[0]["steps"]]
        assert "step-6-homework" in step_ids

        audits = client2.get("/api/v1/audit-logs?limit=100", headers=headers2)
        assert audits.status_code == 200
        actions = [item["action"] for item in audits.json()]
        assert "ROUTINE_STEP_UPSERT" in actions
