"""Stage 8 Performance Benchmark: Unbatched (batch_size=1) vs. Batched (batch_size=50) Persistence."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

# Ensure src/ is importable when run directly as a script
ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from marketmaker.api.routes import create_app  # noqa: E402
from marketmaker.config import AppConfig, DatabaseConfig, LoggingConfig, SecurityConfig  # noqa: E402


def _run_mode_benchmark(
    *,
    num_steps: int,
    batch_size: int,
    checkpoint_interval: int,
    tmp_dir: Path,
) -> dict[str, Any]:
    db_file = tmp_dir / f"bench_{num_steps}_b{batch_size}.db"
    cfg = AppConfig(
        logging=LoggingConfig(level="ERROR", json_format=False),
        database=DatabaseConfig(
            db_path=db_file,
            database_batch_size=batch_size,
            database_busy_timeout_ms=30000,
            database_checkpoint_interval=checkpoint_interval,
        ),
        security=SecurityConfig(environment="development"),
    )
    app = create_app(
        db_path=db_file,
        default_benchmark_json=tmp_dir / "missing.json",
        app_config=cfg,
    )

    tracemalloc.start()
    try:
        with TestClient(app) as client:
            t0 = time.perf_counter()
            start_resp = client.post(
                "/api/simulation/start",
                json={
                    "strategy_name": "adaptive",
                    "scenario": "TOXIC_ORDER_FLOW",
                    "seed": 42,
                    "num_steps": num_steps,
                    "fee_rate_bps": "1.0",
                    "step_delay_ms": 0.0,
                },
            )
            wall_s = time.perf_counter() - t0
            start_resp.raise_for_status()
            sid = start_resp.json()["session_id"]

            # Measure API read latencies across analytics, inventory, and sessions
            read_latencies_ms: list[float] = []
            for _ in range(5):
                for endpoint in (
                    f"/api/analytics?session_id={sid}",
                    f"/api/inventory?session_id={sid}",
                    f"/api/sessions/{sid}",
                ):
                    rt0 = time.perf_counter()
                    r = client.get(endpoint)
                    read_latencies_ms.append((time.perf_counter() - rt0) * 1000.0)
                    r.raise_for_status()

            analytics_payload = client.get(f"/api/analytics?session_id={sid}").json()
            sys_metrics = client.get("/api/system/metrics").json()
    finally:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    lat_arr = np.asarray(read_latencies_ms, dtype=np.float64)
    db_metrics = sys_metrics["database"]
    total_pnl = analytics_payload["metrics"]["total_pnl"]

    return {
        "num_steps": num_steps,
        "batch_size": batch_size,
        "duration_s": round(wall_s, 4),
        "steps_per_second": round(num_steps / wall_s, 2) if wall_s > 0 else 0.0,
        "batch_flush_count": db_metrics["batch_flush_count"],
        "total_db_write_ms": db_metrics["total_batch_write_ms"],
        "avg_db_write_ms": db_metrics["avg_batch_write_ms"],
        "api_read_p50_ms": round(float(np.percentile(lat_arr, 50)), 3),
        "api_read_p95_ms": round(float(np.percentile(lat_arr, 95)), 3),
        "tracemalloc_peak_mb": round(peak_bytes / (1024.0 * 1024.0), 2),
        "process_rss_mb": sys_metrics["api"].get("process_memory_mb"),
        "total_pnl": str(total_pnl),
        "transaction_failures": db_metrics["transaction_failure_count"],
    }


def main() -> None:
    step_counts = [100, 1000, 5000, 10000]
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="mm_stage8_bench_") as tmp_str:
        tmp_dir = Path(tmp_str)
        for steps in step_counts:
            before = _run_mode_benchmark(
                num_steps=steps,
                batch_size=1,
                checkpoint_interval=0,
                tmp_dir=tmp_dir,
            )
            after = _run_mode_benchmark(
                num_steps=steps,
                batch_size=50,
                checkpoint_interval=10,
                tmp_dir=tmp_dir,
            )
            assert before["total_pnl"] == after["total_pnl"], (
                f"P&L mismatch at {steps} steps: before={before['total_pnl']} vs after={after['total_pnl']}"
            )
            speedup = round(before["duration_s"] / after["duration_s"], 2) if after["duration_s"] > 0 else 0.0
            results.append({"steps": steps, "before": before, "after": after, "speedup_x": speedup})

    out_dir = ROOT_DIR / "data" / "benchmark_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "stage8_benchmark.json"
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print("=== Stage 8 Performance Benchmark: Unbatched (batch=1) vs. Batched (batch=50, WAL) ===")
    header = (
        f"{'Steps':>6} | {'Before (s)':>10} | {'Before steps/s':>14} | "
        f"{'After (s)':>9} | {'After steps/s':>13} | {'Speedup':>7} | "
        f"{'DB Write ms':>11} | {'API P95 ms':>10} | {'Peak Mem MB':>11}"
    )
    print(header)
    print("-" * len(header))
    for row in results:
        b = row["before"]
        a = row["after"]
        print(
            f"{row['steps']:>6} | {b['duration_s']:>10.4f} | {b['steps_per_second']:>14.1f} | "
            f"{a['duration_s']:>9.4f} | {a['steps_per_second']:>13.1f} | {row['speedup_x']:>6.2f}x | "
            f"{a['total_db_write_ms']:>11.1f} | {a['api_read_p95_ms']:>10.2f} | {a['tracemalloc_peak_mb']:>11.2f}"
        )
    print(f"\nSaved observed benchmark JSON to: {out_path}")


if __name__ == "__main__":
    main()

