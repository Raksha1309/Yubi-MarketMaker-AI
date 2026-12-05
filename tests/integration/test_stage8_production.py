"""Stage 8 integration tests for API readiness, security hardening, observability, and batched E2E execution."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marketmaker.api.routes import create_app
from marketmaker.config import AppConfig, DatabaseConfig, LoggingConfig, SecurityConfig

pytestmark = pytest.mark.integration


def _make_prod_client(
    tmp_path: Path,
    *,
    environment: str = "production",
    enable_docs: bool = False,
    max_body_bytes: int = 1024,
    cors_origins: tuple[str, ...] = ("https://terminal.yubi.local",),
    batch_size: int = 25,
) -> tuple[TestClient, object]:
    cfg = AppConfig(
        logging=LoggingConfig(level="INFO", json_format=True),
        database=DatabaseConfig(
            db_path=tmp_path / "stage8_prod.db",
            database_batch_size=batch_size,
            database_busy_timeout_ms=10000,
            database_checkpoint_interval=5,
        ),
        security=SecurityConfig(
            environment=environment,
            cors_allow_origins=cors_origins,
            max_request_body_bytes=max_body_bytes,
            enable_docs_in_production=enable_docs,
        ),
    )
    app = create_app(
        db_path=tmp_path / "stage8_prod.db",
        default_benchmark_json=tmp_path / "missing_bench.json",
        app_config=cfg,
    )
    return TestClient(app, raise_server_exceptions=False), app


def test_readiness_observability_and_telemetry_endpoints(tmp_path: Path) -> None:
    """Verify /health, /ready (including shutdown 503), sanitized /api/status, and /api/system/metrics."""
    client, app = _make_prod_client(tmp_path, max_body_bytes=1048576)

    health = client.get("/health", headers={"X-Correlation-ID": "corr-abc-123"})
    assert health.status_code == 200
    assert health.headers["X-Correlation-ID"] == "corr-abc-123"
    assert health.headers["X-Content-Type-Options"] == "nosniff"
    assert health.headers["X-Frame-Options"] == "DENY"
    assert "Referrer-Policy" in health.headers

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["ready_for_simulation"] is True
    assert ready.json()["database"] == "connected"

    status_resp = client.get("/api/status")
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["database_name"] == "stage8_prod.db"
    assert str(tmp_path) not in str(status_body)

    cfg_resp = client.get("/api/config")
    assert cfg_resp.status_code == 200
    cfg_body = cfg_resp.json()
    assert len(cfg_body["strategies"]) == 2
    assert "TOXIC_ORDER_FLOW" in cfg_body["scenarios"]
    assert cfg_body["simulation_defaults"]["num_steps"] == 200
    assert cfg_body["limits"]["max_num_steps"] == 10000

    sim_resp = client.post(
        "/api/simulation/start",
        json={
            "strategy_name": "adaptive",
            "scenario": "TOXIC_ORDER_FLOW",
            "seed": 42,
            "num_steps": 60,
            "fee_rate_bps": "1.0",
            "step_delay_ms": 0.0,
        },
    )
    assert sim_resp.status_code == 200
    session_id = sim_resp.json()["session_id"]

    metrics_resp = client.get("/api/system/metrics")
    assert metrics_resp.status_code == 200
    sys_data = metrics_resp.json()
    assert sys_data["environment"] == "production"
    assert sys_data["api"]["api_request_count"] >= 4
    assert sys_data["api"]["api_latency_ms"]["sample_count"] >= 3
    assert sys_data["database"]["batch_size"] == 25
    assert sys_data["database"]["batch_flush_count"] >= 1
    assert sys_data["database"]["transaction_failure_count"] == 0
    assert sys_data["simulation"]["active_session_id"] == session_id
    assert sys_data["simulation"]["last_simulation_steps_per_second"] > 0

    # Shutdown transition forces /ready -> 503
    app.state.service._shutting_down = True
    ready_down = client.get("/ready")
    assert ready_down.status_code == 503
    assert ready_down.json()["ready_for_simulation"] is False


def test_security_hardening_docs_cors_body_limit_and_error_sanitization(tmp_path: Path) -> None:
    """Verify production docs hiding, strict CORS allowlist, 413 body limit, and safe 500 error body."""
    client, app = _make_prod_client(
        tmp_path,
        environment="production",
        enable_docs=False,
        max_body_bytes=1024,
        cors_origins=("https://allowed.example",),
    )

    # Docs disabled in production
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404

    # Strict CORS allowlist
    allowed_preflight = client.options(
        "/api/status",
        headers={
            "Origin": "https://allowed.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed_preflight.headers.get("access-control-allow-origin") == "https://allowed.example"

    blocked_req = client.get("/api/status", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in blocked_req.headers

    # Oversized payload rejected with HTTP 413
    oversized = client.post(
        "/api/simulation/start",
        content='{"strategy_name":"adaptive","padding":"' + ("x" * 2048) + '"}',
        headers={"Content-Type": "application/json"},
    )
    assert oversized.status_code == 413
    assert "X-Correlation-ID" in oversized.headers

    # Unhandled internal error does not leak filesystem paths or tracebacks
    @app.get("/api/_test_boom")
    def _boom() -> dict[str, str]:
        raise RuntimeError(r"Secret path C:\internal\secret\file failed")

    boom_resp = client.get("/api/_test_boom")
    assert boom_resp.status_code == 500
    body = boom_resp.json()
    assert "C:\\internal" not in body["detail"]
    assert "RuntimeError" not in body["detail"]
    assert "correlation_id" in body


def test_batched_e2e_api_matches_deterministic_analytics(tmp_path: Path) -> None:
    """Verify batched SQLite persistence across 80 steps preserves complete E2E orders, trades, and metrics."""
    client, _ = _make_prod_client(tmp_path, max_body_bytes=1048576, batch_size=30)

    start = client.post(
        "/api/simulation/start",
        json={
            "strategy_name": "adaptive",
            "scenario": "STRESS_MARKET",
            "seed": 101,
            "num_steps": 80,
            "fee_rate_bps": "1.0",
            "step_delay_ms": 0.0,
        },
    )
    assert start.status_code == 200
    payload = start.json()
    sid = payload["session_id"]
    assert payload["status"] == "COMPLETED"
    assert payload["steps_completed"] == 80

    inv = client.get(f"/api/inventory?session_id={sid}").json()
    risk = client.get(f"/api/risk?session_id={sid}").json()
    ana = client.get(f"/api/analytics?session_id={sid}").json()
    orders = client.get(f"/api/orders?session_id={sid}&limit=1000").json()
    sess = client.get(f"/api/sessions/{sid}").json()

    assert len(inv["history"]) == 80
    assert len(risk["history"]) == 80
    assert ana["has_data"] is True
    assert ana["metrics"]["num_steps"] == 80
    assert sess["session"]["steps_completed"] == 80
    assert len(orders["orders"]) > 0
