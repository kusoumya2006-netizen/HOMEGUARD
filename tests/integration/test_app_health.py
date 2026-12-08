from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from homeguard.api.health import RuntimeStatus
from homeguard.app import create_app
from homeguard.config.settings import HomeguardSettings


def test_healthz_and_readyz_lifecycle() -> None:
    app = create_app(HomeguardSettings())

    with TestClient(app) as client:
        runtime: RuntimeStatus = app.state.runtime
        assert runtime.ready is True
        assert runtime.shutting_down is False

        health = client.get("/healthz")
        assert health.status_code == 200
        health_data = health.json()
        assert health_data["status"] == "alive"
        assert health_data["service"] == "homeguard-ai"
        assert health_data["phase"] == "phase-8"
        assert isinstance(health_data["uptime_seconds"], float)
        # /healthz must never leak internal filesystem paths or key metadata
        assert set(health_data.keys()) == {
            "status",
            "service",
            "version",
            "phase",
            "environment",
            "uptime_seconds",
        }

        ready = client.get("/readyz")
        assert ready.status_code == 200
        ready_data = ready.json()
        assert ready_data["status"] == "ready"
        assert ready_data["phase"] == "phase-8"
        assert ready_data["database_ready"] is True
        assert ready_data["recovery_ready"] is True
        assert ready_data["capacity_ok"] is True
        assert ready_data["lan_exposure_allowed"] is False
        assert ready_data["checks"]["process"] == "ok"
        assert ready_data["checks"]["configuration"] == "ok"
        assert ready_data["checks"]["database"] == "ok"
        assert ready_data["checks"]["door_adapter"] == "ok"
        assert ready_data["checks"]["speech_pipeline"] == "ok"
        assert ready_data["checks"]["lan_security"] == "ok"

    assert app.state.runtime.ready is False
    assert app.state.runtime.shutting_down is True


def test_readyz_returns_503_when_shutting_down() -> None:
    app = create_app(HomeguardSettings())

    with TestClient(app) as client:
        app.state.runtime.shutting_down = True
        response = client.get("/readyz")
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "not_ready"
        assert data["lan_exposure_allowed"] is False


def test_request_middleware_logs_metadata_only_never_bodies_or_auth(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(HomeguardSettings())

    with TestClient(app) as client:
        response = client.post(
            "/healthz",
            headers={"Authorization": "Bearer super-secret-jwt-token"},
            json={"password": "do-not-log-this-body", "transcript": "secret child audio text"},
        )
        # /healthz only allows GET, which still exercises the request-logging middleware.
        assert response.status_code == 405

    captured = capsys.readouterr().err
    assert '"message": "http_request"' in captured
    assert '"path": "/healthz"' in captured
    assert '"status_code": 405' in captured
    assert "super-secret-jwt-token" not in captured
    assert "do-not-log-this-body" not in captured
    assert "secret child audio text" not in captured


def test_unhandled_exception_and_uvicorn_logger_sanitize_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(HomeguardSettings())

    @app.get("/boom-test")
    async def _boom() -> dict[str, str]:
        raise RuntimeError('transcript="child secret" dev_db_key=boom-db-secret')

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom-test?secret_query=query-secret-val")
        assert response.status_code == 500

        # Simulate a Uvicorn framework log emitted while running under app logging config.
        logging.getLogger("uvicorn.error").error(
            "uvicorn error Authorization: Basic dXNlcjpwYXNzOTk5",
        )

    captured_err = capsys.readouterr().err
    assert "child secret" not in captured_err
    assert "boom-db-secret" not in captured_err
    assert "query-secret-val" not in captured_err
    assert "dXNlcjpwYXNzOTk5" not in captured_err
    assert "Traceback" not in captured_err

    records = [json.loads(line) for line in captured_err.strip().splitlines()]
    unhandled = next(item for item in records if item["message"] == "unhandled_error")
    assert unhandled["error"]["type"] == "RuntimeError"
    assert "[REDACTED]" in unhandled["error"]["detail"]
    uvicorn_rec = next(item for item in records if item["logger"] == "uvicorn.error")
    assert "[REDACTED]" in uvicorn_rec["message"]
