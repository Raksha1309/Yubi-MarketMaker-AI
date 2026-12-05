"""Stage 7 End-to-End Integration, Database Integrity, Reproducibility & Performance Tests."""

from __future__ import annotations

import json
import sqlite3
import time
import tracemalloc
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from marketmaker.analytics import BenchmarkConfig, BenchmarkScenario, run_single_strategy_benchmark
from marketmaker.analytics.benchmark import generate_scenario_events
from marketmaker.api.routes import create_app
from marketmaker.database import DatabaseManager, DuplicateRecordError
from marketmaker.market import MarketEvent, MarketRegime

pytestmark = pytest.mark.integration


def test_complete_pipeline_and_restart_recovery(tmp_path: Path) -> None:
    """Verify full MarketSimulator->OrderBook->Strategy->Risk->Analytics->SQLite->FastAPI->React contract."""
    db_file = tmp_path / "e2e_restart.db"
    app1 = create_app(db_path=db_file, default_benchmark_json=tmp_path / "missing.json")
    client1 = TestClient(app1)

    start_resp = client1.post(
        "/api/simulation/start",
        json={
            "strategy_name": "adaptive",
            "scenario": "TOXIC_ORDER_FLOW",
            "seed": 42,
            "num_steps": 100,
            "fee_rate_bps": "1.0",
            "max_abs_inventory": 50,
            "max_loss_limit": "500.00",
        },
    )
    assert start_resp.status_code == 200
    payload = start_resp.json()
    session_id = payload["session_id"]
    assert payload["status"] == "COMPLETED"
    assert payload["steps_completed"] == 100

    # Capture live in-process analytics & market/inventory/risk shapes expected by React frontend.
    live_analytics = client1.get("/api/analytics").json()
    live_market = client1.get("/api/market/state").json()
    live_inv = client1.get("/api/inventory").json()
    live_risk = client1.get("/api/risk").json()
    live_orders = client1.get("/api/orders").json()
    live_trades = client1.get("/api/trades").json()
    live_ob = client1.get("/api/orderbook").json()

    assert live_analytics["has_data"] is True
    assert live_market["has_data"] is True
    assert len(live_market["history"]) == 100
    assert live_market["adaptive_quote"] is not None
    assert live_market["baseline_quote"] is not None
    assert len(live_inv["history"]) == 100
    assert len(live_risk["history"]) == 100
    assert len(live_orders["orders"]) > 0
    assert len(live_trades["trades"]) > 0
    assert "bids" in live_ob and "asks" in live_ob

    # Verify React frontend services/api.js references the exact backend paths.
    api_js = (
        Path(__file__).resolve().parents[2] / "frontend" / "src" / "services" / "api.js"
    ).read_text(encoding="utf-8")
    for required_path in (
        "/health",
        "/api/status",
        "/api/simulation/start",
        "/api/simulation/stop",
        "/api/simulation/status",
        "/api/market/state",
        "/api/orderbook",
        "/api/orders",
        "/api/trades",
        "/api/inventory",
        "/api/risk",
        "/api/analytics",
        "/api/benchmarks",
        "/api/sessions",
    ):
        assert required_path in api_js

    # Simulate complete server restart: discard app1/client1, reopen fresh app2 on same SQLite DB.
    del client1
    del app1

    app2 = create_app(db_path=db_file, default_benchmark_json=tmp_path / "missing.json")
    client2 = TestClient(app2)

    assert client2.get("/health").status_code == 200
    sessions_after_restart = client2.get("/api/sessions").json()["sessions"]
    assert len(sessions_after_restart) == 1
    assert sessions_after_restart[0]["session_id"] == session_id

    recovered_analytics = client2.get(f"/api/analytics?session_id={session_id}").json()
    assert recovered_analytics["metrics"] == live_analytics["metrics"]

    session_bundle = client2.get(f"/api/sessions/{session_id}").json()
    assert len(session_bundle["market_events"]) == 100
    assert len(session_bundle["inventory_snapshots"]) == 100
    assert len(session_bundle["risk_decisions"]) == 100
    assert len(session_bundle["trades"]) == len(live_trades["trades"])


def test_database_foreign_keys_rollback_and_corruption_detection(tmp_path: Path) -> None:
    """Verify foreign keys cascade, rollback on error, duplicate protection, and corruption checks."""
    db_file = tmp_path / "integrity.db"
    db = DatabaseManager(db_file)

    db.create_session(
        session_id="sess-fk",
        status="RUNNING",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=1,
        num_steps=2,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000"),
        config={"seed": 1},
    )
    ev = MarketEvent(
        step=1,
        timestamp=1.0,
        previous_mid_price=100.0,
        mid_price=100.1,
        price_change=0.1,
        volatility=0.15,
        drift=0.0,
        regime=MarketRegime.NORMAL,
        orders=(),
    )
    db.insert_market_event("sess-fk", ev)

    # Duplicate event for same (session_id, step) raises DuplicateRecordError without partial writes.
    with pytest.raises(DuplicateRecordError):
        db.insert_market_event("sess-fk", ev)
    assert len(db.get_market_events("sess-fk")) == 1

    # Transaction rollback leaves zero changes on mid-transaction exception.
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO market_events (
                    session_id, step, timestamp, previous_mid_price, mid_price,
                    price_change, volatility, drift, regime, order_flow_count
                ) VALUES ('sess-fk', 2, 2.0, 100.1, 100.2, 0.1, 0.15, 0.0, 'NORMAL', 0)
                """
            )
            raise RuntimeError("Simulated mid-transaction crash")
    assert len(db.get_market_events("sess-fk")) == 1

    # Deleting parent session cascades cleanly to child tables via PRAGMA foreign_keys = ON.
    with db.transaction() as conn:
        conn.execute("DELETE FROM simulation_sessions WHERE session_id = 'sess-fk'")
    assert db.get_market_events("sess-fk") == []

    # Corrupted session JSON must raise explicitly—never silently discard or swallow.
    db.create_session(
        session_id="sess-corrupt",
        status="COMPLETED",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=2,
        num_steps=1,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000"),
        config={"ok": True},
    )
    raw_conn = sqlite3.connect(str(db_file))
    raw_conn.execute(
        "UPDATE simulation_sessions SET config_json = '{corrupted_json' WHERE session_id = 'sess-corrupt'"
    )
    raw_conn.commit()
    raw_conn.close()

    with pytest.raises(json.JSONDecodeError):
        db.get_session("sess-corrupt")


def test_end_to_end_reproducibility_via_api(tmp_path: Path) -> None:
    """Two identical seeded API runs produce identical events, trades, inventory, risk, equity, and metrics."""
    payload = {
        "strategy_name": "adaptive",
        "scenario": "STRESS_MARKET",
        "seed": 77,
        "num_steps": 80,
        "fee_rate_bps": "1.0",
        "max_abs_inventory": 60,
        "max_loss_limit": "800.00",
    }

    c1 = TestClient(create_app(db_path=tmp_path / "rep1.db", default_benchmark_json=tmp_path / "m.json"))
    c2 = TestClient(create_app(db_path=tmp_path / "rep2.db", default_benchmark_json=tmp_path / "m.json"))

    s1 = c1.post("/api/simulation/start", json=payload).json()["session_id"]
    s2 = c2.post("/api/simulation/start", json=payload).json()["session_id"]

    d1 = c1.get(f"/api/sessions/{s1}").json()
    d2 = c2.get(f"/api/sessions/{s2}").json()

    # Strip session_id, DB autoincrement id, and order_id/timestamps that contain session_id or wall-clock.
    assert [
        {k: v for k, v in e.items() if k not in {"id", "session_id"}}
        for e in d1["market_events"]
    ] == [
        {k: v for k, v in e.items() if k not in {"id", "session_id"}}
        for e in d2["market_events"]
    ]
    assert [
        {k: v for k, v in t.items() if k not in {"id", "session_id"}}
        for t in d1["trades"]
    ] == [
        {k: v for k, v in t.items() if k not in {"id", "session_id"}}
        for t in d2["trades"]
    ]
    assert [
        {k: v for k, v in s.items() if k not in {"id", "session_id"}}
        for s in d1["inventory_snapshots"]
    ] == [
        {k: v for k, v in s.items() if k not in {"id", "session_id"}}
        for s in d2["inventory_snapshots"]
    ]
    assert [
        {k: v for k, v in r.items() if k not in {"id", "session_id"}}
        for r in d1["risk_decisions"]
    ] == [
        {k: v for k, v in r.items() if k not in {"id", "session_id"}}
        for r in d2["risk_decisions"]
    ]
    assert d1["performance"]["metrics"] == d2["performance"]["metrics"]


def test_performance_throughput_latency_db_writes_and_memory(tmp_path: Path) -> None:
    """Measure simulation throughput, P50/P95/P99 latency, DB write speed, API latency, and memory."""
    cfg = BenchmarkConfig(num_steps=400, fee_rate_bps=Decimal("1.0"))
    events = generate_scenario_events(BenchmarkScenario.HIGH_VOLATILITY, seed=42, config=cfg)

    tracemalloc.start()
    sim_t0 = time.perf_counter()
    run_res = run_single_strategy_benchmark(
        strategy_name="adaptive",
        events=events,
        scenario=BenchmarkScenario.HIGH_VOLATILITY,
        seed=42,
        split="stress_perf",
        config=cfg,
    )
    sim_wall_s = time.perf_counter() - sim_t0
    _current_mem, peak_mem_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert run_res.latency.steps_per_second > 100.0
    assert run_res.latency.p50_latency_ms >= 0.0
    assert run_res.latency.p95_latency_ms >= run_res.latency.p50_latency_ms
    assert run_res.latency.p99_latency_ms >= run_res.latency.p95_latency_ms
    assert sim_wall_s > 0.0
    assert peak_mem_bytes > 0

    # Measure SQLite persistence and API read latencies separately from simulation compute.
    db_file = tmp_path / "perf.db"
    client = TestClient(create_app(db_path=db_file, default_benchmark_json=tmp_path / "m.json"))

    db_api_t0 = time.perf_counter()
    resp = client.post(
        "/api/simulation/start",
        json={"strategy_name": "adaptive", "scenario": "NORMAL", "seed": 42, "num_steps": 150},
    )
    db_api_wall_s = time.perf_counter() - db_api_t0
    assert resp.status_code == 200
    sid = resp.json()["session_id"]

    api_latencies_ms = []
    for path in ("/health", "/api/analytics", f"/api/sessions/{sid}"):
        t0 = time.perf_counter()
        r = client.get(path)
        t1 = time.perf_counter()
        assert r.status_code == 200
        api_latencies_ms.append((t1 - t0) * 1000.0)

    assert db_api_wall_s > 0.0
    assert float(np.max(api_latencies_ms)) < 2000.0

