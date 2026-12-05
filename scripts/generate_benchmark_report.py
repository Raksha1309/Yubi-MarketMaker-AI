"""Generate Plotly charts and summary report strictly from observed benchmark outputs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd
import plotly.express as px


def parse_args() -> argparse.Namespace:
    """Parse CLI options for benchmark report generation."""
    parser = argparse.ArgumentParser(
        description="Generate Plotly charts and summary tables from benchmark_results."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("data/benchmark_results"),
        help="Directory containing benchmark_summary.json and CSV outputs.",
    )
    return parser.parse_args()


def _compute_drawdown_series(equity: pd.Series) -> pd.Series:
    """Compute percentage drawdown series from an equity column."""
    running_peak = equity.cummax()
    return ((running_peak - equity) / running_peak.replace(0, pd.NA)).fillna(0.0) * 100.0


def main() -> None:
    """Load serialized benchmark results and emit Plotly HTML charts."""
    args = parse_args()
    input_dir = args.input_dir
    charts_dir = input_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    summary_path = input_dir / "benchmark_summary.json"
    metrics_path = input_dir / "benchmark_metrics.csv"
    equity_path = input_dir / "benchmark_equity.csv"
    trades_path = input_dir / "benchmark_trades.csv"

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    metrics_df = pd.read_csv(metrics_path)
    equity_df = pd.read_csv(equity_path)
    trades_df = pd.read_csv(trades_path) if trades_path.exists() and trades_path.stat().st_size > 0 else pd.DataFrame()

    # 1. Equity Curves (mean equity across seeds by split, scenario, strategy, step).
    oos_eq = equity_df[equity_df["split"] == "evaluation_oos"].copy()
    mean_eq = (
        oos_eq.groupby(["scenario", "strategy_name", "step"], as_index=False)["equity"]
        .mean()
    )
    fig_eq = px.line(
        mean_eq,
        x="step",
        y="equity",
        color="strategy_name",
        facet_col="scenario",
        facet_col_wrap=2,
        title="Out-of-Sample Mean Equity Curves (Baseline vs. Adaptive)",
    )
    fig_eq.write_html(charts_dir / "equity_curves.html")

    # 2. Drawdown Curves (representative first eval seed across scenarios).
    first_eval_seed = summary["eval_seeds"][0]
    seed_eq = oos_eq[oos_eq["seed"] == first_eval_seed].copy()
    seed_eq["drawdown_pct"] = seed_eq.groupby(["scenario", "strategy_name"])["equity"].transform(
        _compute_drawdown_series
    )
    fig_dd = px.line(
        seed_eq,
        x="step",
        y="drawdown_pct",
        color="strategy_name",
        facet_col="scenario",
        facet_col_wrap=2,
        title=f"Drawdown (%) Trajectory (OOS Seed {first_eval_seed})",
    )
    fig_dd.write_html(charts_dir / "drawdown_curves.html")

    # 3. Inventory Trajectories.
    fig_inv = px.line(
        seed_eq,
        x="step",
        y="inventory",
        color="strategy_name",
        facet_col="scenario",
        facet_col_wrap=2,
        title=f"Inventory Trajectory (OOS Seed {first_eval_seed})",
    )
    fig_inv.write_html(charts_dir / "inventory_trajectories.html")

    # 4. Quoted Spreads & Toxicity.
    fig_sp = px.line(
        seed_eq.dropna(subset=["quoted_spread"]),
        x="step",
        y="quoted_spread",
        color="strategy_name",
        facet_col="scenario",
        facet_col_wrap=2,
        title=f"Quoted Spread Dynamics (OOS Seed {first_eval_seed})",
    )
    fig_sp.write_html(charts_dir / "spreads_and_markouts.html")

    # 5. Regime / Scenario Mean P&L Comparison Bar Chart.
    oos_metrics = metrics_df[metrics_df["split"] == "evaluation_oos"].copy()
    fig_reg = px.bar(
        oos_metrics.groupby(["scenario", "strategy_name"], as_index=False)["total_pnl"].mean(),
        x="scenario",
        y="total_pnl",
        color="strategy_name",
        barmode="group",
        title="Out-of-Sample Mean Total P&L by Market Scenario",
    )
    fig_reg.write_html(charts_dir / "regime_comparison.html")

    print("=== Generated Benchmark Report Artifacts ===")
    print(f"Summary JSON : {summary_path}")
    print(f"Metrics Rows : {len(metrics_df)} | Equity Rows: {len(equity_df)} | Trade Rows: {len(trades_df)}")
    print(f"Charts Dir   : {charts_dir}")
    for chart_file in sorted(charts_dir.glob("*.html")):
        print(f"  - {chart_file.name}")


if __name__ == "__main__":
    main()
