"""Unit and integration tests for the FastAPI REST service."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marketmaker.api.routes import create_app

pytestmark = pytest.mark.unit


def _client(tmp_path: Path) -> TestClient:
    app = create_app(
        db_path=tmp_path / "api_test.db",
        default_benchmark_json=tmp_path / "nonexistent_benchmark.json",
    )
    return TestClient(app)


def test_health_status_and_empty_state(tmp_path: Path) -> None:
    """Health, status, and empty data endpoints return valid non-fabricated responses."""
    client = _client(tmp_path)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    assert r_health.json()["simulation_only"] is True

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    assert r_status.json()["simulation"]["status"] == "IDLE"

    assert client.get("/api/market/state").json()["has_data"] is False
    assert client.get("/api/orderbook").json()["has_data"] is False
    assert client.get("/api/inventory").json()["has_data"] is False
    assert client.get("/api/risk").json()["has_data"] is False
    assert client.get("/api/analytics").json()["has_data"] is False
    assert client.get("/api/benchmarks").json()["available"] is False
    assert client.get("/api/sessions").json()["sessions"] == []

    assert client.get("/api/sessions/missing-id").status_code == 404


def test_full_simulation_lifecycle_and_validation(tmp_path: Path) -> None:
    """Start synchronous simulation, inspect all telemetry endpoints, and check validation errors."""
    client = _client(tmp_path)

    # Invalid payload rejected with 422.
    bad_resp = client.post("/api/simulation/start", json={"num_steps": 0, "initial_capital": "-5"})
    assert bad_resp.status_code == 422

    # Valid run.
    start_resp = client.post(
        "/api/simulation/start",
        json={
            "strategy_name": "adaptive",
            "scenario": "TOXIC_ORDER_FLOW",
            "seed": 42,
            "num_steps": 40,
            "fee_rate_bps": "1.0",
        },
    )
    assert start_resp.status_code == 200
    data = start_resp.json()
    session_id = data["session_id"]
    assert data["status"] == "COMPLETED"
    assert data["steps_completed"] == 40

    assert client.get("/api/simulation/status").json()["status"] == "COMPLETED"
    assert client.get("/api/market/state").json()["has_data"] is True
    assert client.get("/api/market/state").json()["adaptive_quote"] is not None
    assert client.get("/api/market/state").json()["baseline_quote"] is not None
    assert client.get("/api/orderbook").json()["has_data"] is True
    assert len(client.get("/api/orders").json()["orders"]) > 0
    assert len(client.get("/api/trades").json()["trades"]) > 0

    inv = client.get("/api/inventory").json()
    assert inv["has_data"] is True
    assert len(inv["history"]) == 40

    risk = client.get("/api/risk").json()
    assert risk["has_data"] is True
    assert len(risk["history"]) == 40

    analytics = client.get("/api/analytics").json()
    assert analytics["has_data"] is True
    assert analytics["metrics"]["num_steps"] == 40

    sessions = client.get("/api/sessions").json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == session_id

    detail = client.get(f"/api/sessions/{session_id}")
    assert detail.status_code == 200
    assert detail.json()["session"]["session_id"] == session_id
    assert len(detail.json()["market_events"]) == 40


def test_background_simulation_conflict_and_stop_and_benchmark_endpoint(tmp_path: Path) -> None:
    """Background simulation supports clean stop, rejects concurrent start (409), and runs benchmarks."""
    client = _client(tmp_path)

    r_start = client.post(
        "/api/simulation/start",
        json={
            "strategy_name": "fixed_baseline",
            "scenario": "NORMAL",
            "seed": 7,
            "num_steps": 300,
            "step_delay_ms": 10.0,
            "run_in_background": True,
        },
    )
    assert r_start.status_code == 200
    assert r_start.json()["status"] == "RUNNING"

    # Concurrent start while RUNNING must fail with 409 Conflict.
    r_conflict = client.post(
        "/api/simulation/start",
        json={"num_steps": 10},
    )
    assert r_conflict.status_code == 409

    time.sleep(0.05)
    r_stop = client.post("/api/simulation/stop")
    assert r_stop.status_code == 200
    assert r_stop.json()["status"] in {"STOPPED", "COMPLETED"}

    # Trigger benchmark run via API and fetch via GET /api/benchmarks.
    r_bench = client.post(
        "/api/benchmarks/run",
        json={"num_steps": 25, "fee_rate_bps": "1.0", "dev_seeds": [11], "eval_seeds": [101]},
    )
    assert r_bench.status_code == 200
    assert r_bench.json()["available"] is True
    assert client.get("/api/benchmarks").json()["available"] is True


def test_static_spa_serving_when_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When MM_STATIC_DIR is set, FastAPI serves SPA files alongside API and health routes."""
    static_dir = tmp_path / "dist"
    assets_dir = static_dir / "assets"
    assets_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>Yubi SPA</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    monkeypatch.setenv("MM_STATIC_DIR", str(static_dir))
    client = _client(tmp_path)

    assert client.get("/health").status_code == 200
    assert client.head("/health").status_code == 200

    root_get = client.get("/")
    assert root_get.status_code == 200
    assert "Yubi SPA" in root_get.text
    assert client.head("/").status_code == 200

    asset_get = client.get("/assets/app.js")
    assert asset_get.status_code == 200
    assert "console.log" in asset_get.text

    spa_fallback = client.get("/benchmarks/overview")
    assert spa_fallback.status_code == 200
    assert "Yubi SPA" in spa_fallback.text

    assert client.get("/api/does-not-exist").status_code == 404

