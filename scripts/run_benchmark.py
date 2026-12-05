"""Run the Stage 5 controlled Baseline vs. Adaptive market-making benchmark."""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path

from marketmaker.analytics import (
    BenchmarkConfig,
    BenchmarkRunner,
    export_benchmark_results,
)
from marketmaker.logging_config import setup_logging


def parse_args() -> argparse.Namespace:
    """Parse CLI options for the multi-scenario benchmark."""
    parser = argparse.ArgumentParser(
        description="Execute Baseline vs. Adaptive benchmark across 5 scenarios and dev/eval seeds."
    )
    parser.add_argument("--steps", type=int, default=300, help="Steps per simulation run.")
    parser.add_argument("--fee-bps", type=str, default="1.0", help="Transaction fee in basis points.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/benchmark_results"),
        help="Directory to write benchmark JSON and CSV files.",
    )
    return parser.parse_args()


def main() -> None:
    """Run all benchmark scenarios and serialize observed results."""
    args = parse_args()
    setup_logging(level="WARNING")

    config = BenchmarkConfig(
        num_steps=args.steps,
        fee_rate_bps=Decimal(args.fee_bps),
    )
    runner = BenchmarkRunner(config)
    suite_result = runner.run_all()
    paths = export_benchmark_results(suite_result, args.output_dir)

    print("=== Yubi MarketMaker AI: Stage 5 Benchmark Complete ===")
    print(f"Total Runs Executed : {len(suite_result.runs)}")
    print(f"Steps Per Run       : {config.num_steps} (dt={config.dt_seconds}s)")
    print(f"Transaction Fee     : {config.fee_rate_bps} bps (zero_fee={config.fee_rate_bps == Decimal('0')})")
    print(f"Dev Seeds           : {list(config.dev_seeds)}")
    print(f"Eval (OOS) Seeds    : {list(config.eval_seeds)}")
    print("Exported Artifacts:")
    for key, path in paths.items():
        print(f"  - {key:<12}: {path}")

    print("\n--- Aggregate Summary (Evaluation Out-of-Sample Split) ---")
    for agg in suite_result.aggregates:
        if agg.split != "evaluation_oos":
            continue
        sharpe_str = f"{agg.mean_sharpe_per_step:.4f}" if agg.mean_sharpe_per_step is not None else "N/A"
        print(
            f"{agg.scenario.value:<18} | {agg.strategy_name:<14} | "
            f"mean_pnl={agg.mean_pnl:>8.2f} (95% CI [{agg.pnl_ci_95_low:>7.2f}, {agg.pnl_ci_95_high:>7.2f}]) | "
            f"sharpe/step={sharpe_str} | worst_dd={agg.worst_drawdown_pct * 100:5.2f}% | "
            f"fill_rate={agg.mean_fill_rate:5.2f} | steps/s={agg.mean_steps_per_second:7.1f}"
        )


if __name__ == "__main__":
    main()

