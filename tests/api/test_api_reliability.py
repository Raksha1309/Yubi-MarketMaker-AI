"""Stage 7 API Reliability, Lifecycle, Concurrency, and Failure-Mode Tests."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marketmaker.api.routes import create_app

pytestmark = pytest.mark.integration


def _make_client(tmp_path: Path) -> tuple[TestClient, object]:
    app = create_app(
        db_path=tmp_path / "api_rel.db",
        default_benchmark_json=tmp_path / "missing_bench.json",
    )
    return TestClient(app), app


def test_all_endpoints_validation_and_missing_session_errors(tmp_path: Path) -> None:
    """Verify valid/invalid requests, 422 validation, and 404 missing session handling."""
    client, _ = _make_client(tmp_path)

    # Validation errors -> 422
    assert client.post("/api/simulation/start", json={"num_steps": -5}).status_code == 422
    assert client.post("/api/simulation/start", json={"scenario": "UNKNOWN"}).status_code == 422
    assert client.post("/api/simulation/start", json={"strategy_name": "magic"}).status_code == 422
    assert client.get("/api/orderbook?levels=0").status_code == 422
    assert client.get("/api/orders?limit=99999").status_code == 422
    assert client.get("/api/sessions?limit=0").status_code == 422
    assert client.post("/api/benchmarks/run", json={"num_steps": 1}).status_code == 422

    # Missing session IDs -> 404 across every session-scoped endpoint
    for path in (
        "/api/sessions/nonexistent",
        "/api/market/state?session_id=nonexistent",
        "/api/orders?session_id=nonexistent",
        "/api/trades?session_id=nonexistent",
        "/api/inventory?session_id=nonexistent",
        "/api/risk?session_id=nonexistent",
        "/api/analytics?session_id=nonexistent",
    ):
        resp = client.get(path)
        assert resp.status_code == 404, f"Expected 404 on {path}, got {resp.status_code}"

    # Idempotent stop when IDLE
    stop_idle = client.post("/api/simulation/stop")
    assert stop_idle.status_code == 200
    assert stop_idle.json()["status"] == "IDLE"


def test_background_execution_live_polling_concurrency_and_stop(tmp_path: Path) -> None:
    """Verify live polling during active background simulation, 409 conflict, and clean stop."""
    client, _ = _make_client(tmp_path)

    r_start = client.post(
        "/api/simulation/start",
        json={
            "strategy_name": "adaptive",
            "scenario": "HIGH_VOLATILITY",
            "seed": 19,
            "num_steps": 120,
            "step_delay_ms": 15.0,
            "run_in_background": True,
        },
    )
    assert r_start.status_code == 200
    sid = r_start.json()["session_id"]
    assert r_start.json()["status"] == "RUNNING"

    # Concurrent start rejected with 409 Conflict.
    r_conflict = client.post("/api/simulation/start", json={"num_steps": 20})
    assert r_conflict.status_code == 409

    # Poll live endpoints while background worker is actively running.
    time.sleep(0.08)
    for path in (
        "/api/status",
        "/api/simulation/status",
        "/api/market/state",
        "/api/orderbook",
        "/api/orders",
        "/api/trades",
        "/api/inventory",
        "/api/risk",
        "/api/analytics",
    ):
        r = client.get(path)
        assert r.status_code == 200, f"Live polling failed on {path}: {r.text}"

    # Stop simulation cleanly.
    r_stop = client.post("/api/simulation/stop")
    assert r_stop.status_code == 200
    assert r_stop.json()["status"] in {"STOPPED", "COMPLETED"}

    # Persisted session remains retrievable after stop.
    detail = client.get(f"/api/sessions/{sid}")
    assert detail.status_code == 200
    assert detail.json()["session"]["session_id"] == sid
    assert detail.json()["session"]["steps_completed"] > 0


def test_database_connectivity_failure_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Database operational failures return structured 503 responses instead of crashes."""
    client, app = _make_client(tmp_path)

    # Confirm healthy first.
    assert client.get("/health").status_code == 200

    # Simulate SQLite outage/corruption on DB connections.
    def _broken_connect() -> sqlite3.Connection:
        raise sqlite3.OperationalError("simulated disk I/O failure")

    monkeypatch.setattr(app.state.db, "_connect", _broken_connect)

    r_health = client.get("/health")
    assert r_health.status_code == 503
    assert r_health.json()["database"] == "disconnected"

    r_sessions = client.get("/api/sessions")
    assert r_sessions.status_code == 503
    assert "Database connectivity error" in r_sessions.json()["detail"]

    r_status = client.get("/api/status")
    assert r_status.status_code == 503

