"""Performance analytics, PnL decomposition, and multi-scenario benchmarking."""

from __future__ import annotations

from marketmaker.analytics.benchmark import (
    AggregatedGroupMetrics,
    BenchmarkConfig,
    BenchmarkRunner,
    BenchmarkScenario,
    BenchmarkSuiteResult,
    LatencyMetrics,
    PairedComparison,
    SingleRunResult,
    aggregate_benchmark_runs,
    export_benchmark_results,
    generate_scenario_events,
    run_single_strategy_benchmark,
)
from marketmaker.analytics.metrics import (
    OrderExecutionSummary,
    PerformanceMetrics,
    StepRecord,
    TradeMetricRecord,
    compute_max_drawdown,
    compute_performance_metrics,
    compute_sharpe_ratio,
    compute_step_returns,
    summarize_orders,
)

__all__ = [
    "AggregatedGroupMetrics",
    "BenchmarkConfig",
    "BenchmarkRunner",
    "BenchmarkScenario",
    "BenchmarkSuiteResult",
    "LatencyMetrics",
    "OrderExecutionSummary",
    "PairedComparison",
    "PerformanceMetrics",
    "SingleRunResult",
    "StepRecord",
    "TradeMetricRecord",
    "aggregate_benchmark_runs",
    "compute_max_drawdown",
    "compute_performance_metrics",
    "compute_sharpe_ratio",
    "compute_step_returns",
    "export_benchmark_results",
    "generate_scenario_events",
    "run_single_strategy_benchmark",
    "summarize_orders",
]
