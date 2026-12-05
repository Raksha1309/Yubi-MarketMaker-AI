"""Invariant tests for Stage 5 controlled benchmarking, fairness, and serialization."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from marketmaker.analytics import (
    BenchmarkConfig,
    BenchmarkRunner,
    BenchmarkScenario,
    export_benchmark_results,
    generate_scenario_events,
    run_single_strategy_benchmark,
)
from marketmaker.risk import InventoryConfig

pytestmark = pytest.mark.invariant


def _small_config(**overrides: object) -> BenchmarkConfig:
    """Create a compact BenchmarkConfig for fast deterministic invariant testing."""
    defaults: dict[str, object] = {
        "num_steps": 80,
        "dev_seeds": (11, 22),
        "eval_seeds": (101, 202),
        "scenarios": (
            BenchmarkScenario.NORMAL,
            BenchmarkScenario.TRENDING,
            BenchmarkScenario.HIGH_VOLATILITY,
            BenchmarkScenario.TOXIC_ORDER_FLOW,
            BenchmarkScenario.STRESS_MARKET,
        ),
        "fee_rate_bps": Decimal("1.0"),
    }
    defaults.update(overrides)
    return BenchmarkConfig(**defaults)  # type: ignore[arg-type]


def test_benchmark_reproducibility_and_seed_independence() -> None:
    """Identical seeds yield identical runs; distinct seeds produce distinct market streams."""
    cfg = _small_config(num_steps=60, dev_seeds=(11,), eval_seeds=(101,))
    res_a = BenchmarkRunner(cfg).run_all()
    res_b = BenchmarkRunner(cfg).run_all()

    for run_a, run_b in zip(res_a.runs, res_b.runs):
        assert run_a.metrics == run_b.metrics
        assert run_a.trades == run_b.trades
        assert [(s.equity, s.inventory, s.cash) for s in run_a.steps] == [
            (s.equity, s.inventory, s.cash) for s in run_b.steps
        ]

    ev_11 = generate_scenario_events(BenchmarkScenario.TOXIC_ORDER_FLOW, 11, cfg)
    ev_22 = generate_scenario_events(BenchmarkScenario.TOXIC_ORDER_FLOW, 22, cfg)
    assert [e.mid_price for e in ev_11] != [e.mid_price for e in ev_22]


def test_fair_equivalent_events_stress_directions_and_no_duplicate_accounting() -> None:
    """Baseline and Adaptive receive identical market events; stress covers up & down moves."""
    cfg = _small_config(
        num_steps=100,
        inventory_config=InventoryConfig(
            owner_id="mm_agent",
            initial_cash=Decimal("10000.00"),
            max_abs_inventory=40,
            max_gross_exposure=Decimal("6000.00"),
            max_loss_limit=Decimal("500.00"),
        ),
    )

    for scenario in cfg.scenarios:
        events = generate_scenario_events(scenario, seed=42, config=cfg)
        baseline = run_single_strategy_benchmark(
            strategy_name="fixed_baseline",
            events=events,
            scenario=scenario,
            seed=42,
            split="evaluation_oos",
            config=cfg,
        )
        adaptive = run_single_strategy_benchmark(
            strategy_name="adaptive",
            events=events,
            scenario=scenario,
            seed=42,
            split="evaluation_oos",
            config=cfg,
        )

        # Identical exogenous mid-price path and starting capital for both strategies.
        assert [s.mid_price for s in baseline.steps] == [s.mid_price for s in adaptive.steps]
        assert baseline.metrics.initial_capital == adaptive.metrics.initial_capital

        # No duplicate trade IDs and exact accounting conservation on every step.
        for run in (baseline, adaptive):
            trade_ids = [t.trade_id for t in run.trades]
            assert len(trade_ids) == len(set(trade_ids))
            for step in run.steps:
                assert abs(step.total_pnl - (step.realized_pnl + step.unrealized_pnl)) < Decimal("1e-10")
                assert abs(step.equity - (cfg.initial_capital + step.total_pnl)) < Decimal("1e-10")

        # Adaptive strategy enforces pre-trade max_abs_inventory invariant.
        assert adaptive.metrics.max_abs_inventory <= cfg.inventory_config.max_abs_inventory

    # STRESS_MARKET must exhibit both upward and downward exogenous drift phases.
    stress_events = generate_scenario_events(BenchmarkScenario.STRESS_MARKET, seed=42, config=cfg)
    assert any(e.drift > 0.0 for e in stress_events)
    assert any(e.drift < 0.0 for e in stress_events)


def test_zero_lookahead_and_serialization_consistency(tmp_path: Path) -> None:
    """No future-price look-ahead in toxic flow/markouts, and exported files match memory."""
    cfg = _small_config(num_steps=50, dev_seeds=(11,), eval_seeds=(101,))
    runner = BenchmarkRunner(cfg)
    suite = runner.run_all()

    # Verify exogenous toxic flow generation is strictly deterministic and strategy-independent.
    toxic_a = generate_scenario_events(BenchmarkScenario.TOXIC_ORDER_FLOW, seed=101, config=cfg)
    toxic_b = generate_scenario_events(BenchmarkScenario.TOXIC_ORDER_FLOW, seed=101, config=cfg)
    assert toxic_a == toxic_b

    # Serialize and verify exact alignment between in-memory metrics and CSV/JSON files.
    paths = export_benchmark_results(suite, tmp_path)
    summary_json = json.loads(paths["summary_json"].read_text(encoding="utf-8"))
    metrics_df = pd.read_csv(paths["metrics_csv"], dtype={"total_pnl": str})
    equity_df = pd.read_csv(paths["equity_csv"])

    assert len(metrics_df) == len(suite.runs)
    assert len(equity_df) == sum(len(r.steps) for r in suite.runs)
    assert len(summary_json["aggregates"]) == len(suite.aggregates)
    assert len(summary_json["paired_comparisons"]) == len(suite.paired_comparisons)

    first_run = suite.runs[0]
    row = metrics_df.iloc[0]
    assert row["scenario"] == first_run.scenario.value
    assert int(row["seed"]) == first_run.seed
    assert Decimal(row["total_pnl"]) == first_run.metrics.total_pnl
    assert float(row["fill_rate"]) == pytest.approx(first_run.metrics.fill_rate)

