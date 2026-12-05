"""Controlled multi-scenario, multi-seed benchmarking for Baseline vs. Adaptive Market Makers."""

from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from enum import Enum
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator

from marketmaker.analytics.metrics import (
    PerformanceMetrics,
    StepRecord,
    TradeMetricRecord,
    compute_performance_metrics,
    summarize_orders,
)
from marketmaker.logging_config import get_logger
from marketmaker.market import (
    MarketEvent,
    MarketRegime,
    MarketSimulationConfig,
    MarketSimulator,
    MarketState,
    OrderFlowEvent,
    OrderSide,
    RegimeParameters,
    default_regime_params,
)
from marketmaker.orderbook import ExecutionEngine, OrderBook, OrderBookConfig, Trade
from marketmaker.risk import (
    AdverseSelectionConfig,
    AdverseSelectionDetector,
    InventoryConfig,
    InventoryManager,
    RiskAction,
    RiskDecisionConfig,
    RiskDecisionEngine,
    RiskLimitStatus,
    RiskManagedAgentCoordinator,
)
from marketmaker.strategy import (
    FixedSpreadMarketMaker,
    MarketMaker,
    MarketMakingConfig,
    StrategyMode,
    to_execution_requests,
)

logger = get_logger("analytics.benchmark")

# Student-t 97.5th percentile two-sided 95% CI critical values by degrees of freedom (df = n - 1).
_T_CRIT_95: dict[int, float] = {
    1: 12.7062,
    2: 4.3027,
    3: 3.1824,
    4: 2.7764,
    5: 2.5706,
    6: 2.4469,
    7: 2.3646,
    8: 2.3060,
    9: 2.2622,
    10: 2.2281,
    15: 2.1314,
    20: 2.0860,
    25: 2.0595,
    30: 2.0423,
}


def _t_critical_95(sample_size: int) -> float:
    """Return 95% two-sided t-critical value for ``sample_size`` (falls back to 1.96 for n > 30)."""
    df = sample_size - 1
    if df <= 0:
        return 0.0
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    if df > 30:
        return 1.96
    # Linear interpolation between nearest tabulated df values.
    keys = sorted(_T_CRIT_95)
    lower = max(k for k in keys if k < df)
    upper = min(k for k in keys if k > df)
    frac = (df - lower) / (upper - lower)
    return _T_CRIT_95[lower] + frac * (_T_CRIT_95[upper] - _T_CRIT_95[lower])


class BenchmarkScenario(str, Enum):
    """Supported deterministic benchmark market scenarios."""

    NORMAL = "NORMAL"
    TRENDING = "TRENDING"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    TOXIC_ORDER_FLOW = "TOXIC_ORDER_FLOW"
    STRESS_MARKET = "STRESS_MARKET"


class BenchmarkConfig(BaseModel):
    """Configuration controlling scenarios, seeds, fees, capital, and agent settings."""

    model_config = ConfigDict(frozen=True)

    num_steps: int = Field(default=300, gt=1)
    dt_seconds: float = Field(default=1.0, gt=0.0, allow_inf_nan=False)
    annualization_steps_per_year: float | None = Field(
        default=None,
        description="Optional explicit steps/year for annualized Sharpe; None skips arbitrary annualization.",
    )
    initial_price: Decimal = Field(default=Decimal("100.00"), gt=Decimal("0"))
    tick_size: Decimal = Field(default=Decimal("0.01"), gt=Decimal("0"))
    initial_capital: Decimal = Field(default=Decimal("10000.00"), gt=Decimal("0"))
    fee_rate_bps: Decimal = Field(
        default=Decimal("1.0"),
        ge=Decimal("0"),
        description="Transaction fee in basis points per notional traded (0 explicitly labelled zero-fee).",
    )
    dev_seeds: tuple[int, ...] = Field(default=(11, 22, 33, 44, 55))
    eval_seeds: tuple[int, ...] = Field(default=(101, 202, 303, 404, 505))
    scenarios: tuple[BenchmarkScenario, ...] = Field(
        default=(
            BenchmarkScenario.NORMAL,
            BenchmarkScenario.TRENDING,
            BenchmarkScenario.HIGH_VOLATILITY,
            BenchmarkScenario.TOXIC_ORDER_FLOW,
            BenchmarkScenario.STRESS_MARKET,
        )
    )
    toxic_lookahead_horizon: int = Field(default=3, ge=1)
    toxic_flow_probability: float = Field(default=0.70, ge=0.0, le=1.0)
    strategy_config: MarketMakingConfig = Field(
        default_factory=lambda: MarketMakingConfig(
            tick_size=Decimal("0.01"),
            quote_size=10,
            base_half_spread=Decimal("0.08"),
            risk_aversion=Decimal("0.15"),
            time_horizon=Decimal("1.0"),
            dt=Decimal("1.0"),
            volatility_multiplier=Decimal("0.50"),
        )
    )
    inventory_config: InventoryConfig = Field(
        default_factory=lambda: InventoryConfig(
            owner_id="mm_agent",
            initial_cash=Decimal("10000.00"),
            max_abs_inventory=100,
            max_gross_exposure=Decimal("15000.00"),
            max_loss_limit=Decimal("1000.00"),
        )
    )
    adverse_selection_config: AdverseSelectionConfig = Field(
        default_factory=lambda: AdverseSelectionConfig(
            markout_horizon_steps=4,
            rolling_window=20,
            ewma_alpha=Decimal("0.30"),
            markout_scale=Decimal("0.50"),
        )
    )
    risk_decision_config: RiskDecisionConfig = Field(
        default_factory=lambda: RiskDecisionConfig(tick_size=Decimal("0.01"))
    )

    @field_validator("initial_price", "tick_size", "initial_capital", "fee_rate_bps")
    @classmethod
    def validate_finite_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Decimal parameter must be finite, got {value}.")
        return value


class LatencyMetrics(BaseModel):
    """Wall-clock execution performance measured with time.perf_counter()."""

    model_config = ConfigDict(frozen=True)

    total_runtime_seconds: float = Field(..., ge=0.0)
    average_step_latency_ms: float = Field(..., ge=0.0)
    p50_latency_ms: float = Field(..., ge=0.0)
    p95_latency_ms: float = Field(..., ge=0.0)
    p99_latency_ms: float = Field(..., ge=0.0)
    steps_per_second: float = Field(..., ge=0.0)


class SingleRunResult(BaseModel):
    """Complete observed outputs of running one strategy on one (scenario, seed)."""

    model_config = ConfigDict(frozen=True)

    split: str
    scenario: BenchmarkScenario
    seed: int
    strategy_name: str
    metrics: PerformanceMetrics
    latency: LatencyMetrics
    steps: tuple[StepRecord, ...]
    trades: tuple[TradeMetricRecord, ...]


class AggregatedGroupMetrics(BaseModel):
    """Multi-seed aggregate statistics for a (split, scenario, strategy) group."""

    model_config = ConfigDict(frozen=True)

    split: str
    scenario: BenchmarkScenario
    strategy_name: str
    num_seeds: int
    zero_fee_assumptions: bool
    mean_pnl: float
    median_pnl: float
    std_pnl: float
    pnl_ci_95_low: float
    pnl_ci_95_high: float
    mean_sharpe_per_step: float | None
    worst_drawdown_pct: float
    worst_drawdown_abs: float
    mean_average_inventory: float
    mean_abs_inventory: float
    total_risk_violations: int
    mean_risk_violations: float
    mean_fill_rate: float
    mean_steps_per_second: float
    mean_p50_latency_ms: float
    mean_p95_latency_ms: float
    mean_p99_latency_ms: float


class PairedComparison(BaseModel):
    """Paired (Adaptive - Fixed Baseline) comparison over identical seeds and events."""

    model_config = ConfigDict(frozen=True)

    split: str
    scenario: BenchmarkScenario
    num_seeds: int
    mean_pnl_diff: float
    std_pnl_diff: float
    paired_ci_95_low: float
    paired_ci_95_high: float
    adaptive_wins: int
    baseline_wins: int
    ties: int
    statistically_significant_95: bool


class BenchmarkSuiteResult(BaseModel):
    """Top-level serializable benchmark output across development and OOS evaluation seeds."""

    model_config = ConfigDict(frozen=True)

    config: BenchmarkConfig
    runs: tuple[SingleRunResult, ...]
    aggregates: tuple[AggregatedGroupMetrics, ...]
    paired_comparisons: tuple[PairedComparison, ...]


def _absorbing_matrix(regime: MarketRegime) -> dict[MarketRegime, dict[MarketRegime, float]]:
    """Return a Markov transition matrix locked to a single regime."""
    return {
        src: {dst: (1.0 if dst == regime else 0.0) for dst in MarketRegime}
        for src in MarketRegime
    }


def generate_scenario_events(
    scenario: BenchmarkScenario,
    seed: int,
    config: BenchmarkConfig,
) -> tuple[MarketEvent, ...]:
    """Generate an immutable, strategy-independent ``MarketEvent`` stream for ``(scenario, seed)``."""
    base_params = default_regime_params()

    if scenario == BenchmarkScenario.NORMAL:
        sim_cfg = MarketSimulationConfig(
            seed=seed,
            initial_price=float(config.initial_price),
            dt=config.dt_seconds,
            initial_regime=MarketRegime.NORMAL,
            regime_params=base_params,
            transition_matrix=_absorbing_matrix(MarketRegime.NORMAL),
        )
        return tuple(MarketSimulator(sim_cfg).run(num_steps=config.num_steps))

    if scenario == BenchmarkScenario.TRENDING:
        params = dict(base_params)
        params[MarketRegime.TRENDING] = RegimeParameters(
            drift=0.06,
            volatility=0.18,
            arrival_rate=4.0,
            buy_probability=0.58,
            mean_order_size=10.0,
        )
        sim_cfg = MarketSimulationConfig(
            seed=seed,
            initial_price=float(config.initial_price),
            dt=config.dt_seconds,
            initial_regime=MarketRegime.TRENDING,
            regime_params=params,
            transition_matrix=_absorbing_matrix(MarketRegime.TRENDING),
        )
        return tuple(MarketSimulator(sim_cfg).run(num_steps=config.num_steps))

    if scenario == BenchmarkScenario.HIGH_VOLATILITY:
        params = dict(base_params)
        params[MarketRegime.HIGH_VOLATILITY] = RegimeParameters(
            drift=0.0,
            volatility=0.65,
            arrival_rate=6.0,
            buy_probability=0.50,
            mean_order_size=14.0,
        )
        sim_cfg = MarketSimulationConfig(
            seed=seed,
            initial_price=float(config.initial_price),
            dt=config.dt_seconds,
            initial_regime=MarketRegime.HIGH_VOLATILITY,
            regime_params=params,
            transition_matrix=_absorbing_matrix(MarketRegime.HIGH_VOLATILITY),
        )
        return tuple(MarketSimulator(sim_cfg).run(num_steps=config.num_steps))

    if scenario == BenchmarkScenario.TOXIC_ORDER_FLOW:
        horizon = config.toxic_lookahead_horizon
        sim_cfg = MarketSimulationConfig(
            seed=seed,
            initial_price=float(config.initial_price),
            dt=config.dt_seconds,
            initial_regime=MarketRegime.NORMAL,
        )
        raw_events = MarketSimulator(sim_cfg).run(num_steps=config.num_steps + horizon)
        flow_rng = np.random.default_rng(seed + 10_000)

        toxic_events: list[MarketEvent] = []
        order_id_counter = 1
        for idx in range(config.num_steps):
            ev = raw_events[idx]
            exogenous_future_delta = raw_events[idx + horizon].mid_price - ev.mid_price

            # Generate informed exogenous flow aligned with future exogenous price innovation.
            if abs(exogenous_future_delta) > 1e-6 and bool(
                flow_rng.random() < config.toxic_flow_probability
            ):
                informed_side = OrderSide.BUY if exogenous_future_delta > 0.0 else OrderSide.SELL
                n_toxic = int(flow_rng.integers(2, 5))
                orders = []
                for _ in range(n_toxic):
                    orders.append(
                        OrderFlowEvent(
                            order_id=order_id_counter,
                            timestamp=ev.timestamp,
                            side=informed_side,
                            quantity=int(flow_rng.integers(8, 22)),
                            regime=ev.regime,
                        )
                    )
                    order_id_counter += 1
                toxic_events.append(ev.model_copy(update={"orders": tuple(orders)}))
            else:
                reindexed = []
                for o in ev.orders:
                    reindexed.append(o.model_copy(update={"order_id": order_id_counter}))
                    order_id_counter += 1
                toxic_events.append(ev.model_copy(update={"orders": tuple(reindexed)}))

        return tuple(toxic_events)

    # STRESS_MARKET: explicit upward shock phase followed by downward crash phase.
    stress_rng = np.random.default_rng(seed + 20_000)
    n = config.num_steps
    up_start = max(1, int(0.20 * n))
    up_end = max(up_start + 1, int(0.42 * n))
    down_start = max(up_end + 1, int(0.55 * n))
    down_end = max(down_start + 1, int(0.78 * n))

    price = float(config.initial_price)
    dt = config.dt_seconds
    min_price = 0.05
    stress_events: list[MarketEvent] = []
    order_id_counter = 1

    for step in range(1, n + 1):
        ts = round(step * dt, 10)
        if up_start <= step <= up_end:
            # Upward shock stress: strong positive jump-drift + buy pressure.
            drift = 0.35
            vol = 0.90
            buy_prob = 0.72
            arrival_rate = 7.0
            regime = MarketRegime.HIGH_VOLATILITY
        elif down_start <= step <= down_end:
            # Downward crash stress: sharp negative drift + sell panic.
            drift = -0.45
            vol = 1.05
            buy_prob = 0.25
            arrival_rate = 8.0
            regime = MarketRegime.HIGH_VOLATILITY
        else:
            drift = 0.0
            vol = 0.45
            buy_prob = 0.50
            arrival_rate = 5.0
            regime = MarketRegime.HIGH_VOLATILITY

        eps = float(stress_rng.standard_normal())
        next_price = max(min_price, price + drift * dt + vol * math.sqrt(dt) * eps)

        n_orders = int(stress_rng.poisson(arrival_rate * dt))
        orders = []
        for _ in range(n_orders):
            side = OrderSide.BUY if bool(stress_rng.random() < buy_prob) else OrderSide.SELL
            qty = int(1 + stress_rng.poisson(12.0))
            orders.append(
                OrderFlowEvent(
                    order_id=order_id_counter,
                    timestamp=ts,
                    side=side,
                    quantity=qty,
                    regime=regime,
                )
            )
            order_id_counter += 1

        stress_events.append(
            MarketEvent(
                step=step,
                timestamp=ts,
                previous_mid_price=price,
                mid_price=next_price,
                price_change=next_price - price,
                volatility=vol,
                drift=drift,
                regime=regime,
                orders=tuple(orders),
            )
        )
        price = next_price

    return tuple(stress_events)


def run_single_strategy_benchmark(
    *,
    strategy_name: str,
    events: Sequence[MarketEvent],
    scenario: BenchmarkScenario,
    seed: int,
    split: str,
    config: BenchmarkConfig,
) -> SingleRunResult:
    """Execute one strategy on pre-generated ``events`` and measure metrics & latency."""
    if strategy_name not in {"fixed_baseline", "adaptive"}:
        raise ValueError(f"Unsupported strategy_name: {strategy_name}")

    owner_id = config.inventory_config.owner_id
    inv_cfg = config.inventory_config.model_copy(update={"initial_cash": config.initial_capital})
    inv_mgr = InventoryManager(inv_cfg)
    as_det = AdverseSelectionDetector(config.adverse_selection_config, owner_id=owner_id)
    book = OrderBook(OrderBookConfig(tick_size=config.tick_size))
    exec_engine = ExecutionEngine(book)

    if strategy_name == "fixed_baseline":
        baseline_cfg = config.strategy_config.model_copy(
            update={"strategy_mode": StrategyMode.FIXED_BASELINE}
        )
        baseline_mm = FixedSpreadMarketMaker(baseline_cfg)
        coord = None
    else:
        adaptive_cfg = config.strategy_config.model_copy(
            update={"strategy_mode": StrategyMode.ADAPTIVE}
        )
        adaptive_mm = MarketMaker(adaptive_cfg)
        risk_engine = RiskDecisionEngine(config.risk_decision_config)
        coord = RiskManagedAgentCoordinator(adaptive_mm, inv_mgr, as_det, risk_engine)

    step_records: list[StepRecord] = []
    trade_records: list[TradeMetricRecord] = []
    cumulative_fees = Decimal("0")
    quote_seq = 0

    def _record_agent_trades(
        trades: Sequence[Trade],
        step_num: int,
        mark_dec: Decimal,
    ) -> None:
        nonlocal cumulative_fees
        for trade in trades:
            prev_realized = inv_mgr.realized_pnl
            prev_inv = inv_mgr.inventory
            applied = inv_mgr.process_trade(trade, book)
            if not applied:
                continue

            as_det.record_trade(trade, book, fill_step=step_num, mid_price_at_fill=mark_dec)
            buy_order = book.get_order(trade.buy_order_id)
            side = OrderSide.BUY if buy_order.owner_id == owner_id else OrderSide.SELL
            fee = (
                trade.execution_price
                * Decimal(trade.execution_quantity)
                * config.fee_rate_bps
            ) / Decimal("10000")
            cumulative_fees += fee
            realized_delta = inv_mgr.realized_pnl - prev_realized
            is_closing = (prev_inv > 0 and side == OrderSide.SELL) or (
                prev_inv < 0 and side == OrderSide.BUY
            )
            exec_spread = Decimal("2") * abs(trade.execution_price - mark_dec)

            trade_records.append(
                TradeMetricRecord(
                    trade_id=trade.trade_id,
                    step=step_num,
                    timestamp=trade.timestamp,
                    side=side,
                    quantity=trade.execution_quantity,
                    execution_price=trade.execution_price,
                    mid_price_at_fill=mark_dec,
                    execution_spread=exec_spread,
                    fee_paid=fee,
                    realized_pnl_delta=realized_delta,
                    is_closing_trade=is_closing,
                )
            )

    run_start = time.perf_counter()

    for event in events:
        step_start = time.perf_counter()
        mark_dec = Decimal(str(event.mid_price))
        state = MarketState(
            step=event.step,
            timestamp=event.timestamp,
            mid_price=event.mid_price,
            volatility=event.volatility,
            drift=event.drift,
            regime=event.regime,
        )

        quoted_bid: Decimal | None = None
        quoted_ask: Decimal | None = None
        quoted_spread: Decimal | None = None

        if coord is not None:
            # Adaptive strategy with full Stage 4 risk gating.
            as_det.observe_market(state.step, mark_dec)
            as_snap = as_det.snapshot()
            as_cfg = as_det.config
            decision = coord.risk_engine.evaluate(
                inventory_manager=inv_mgr,
                mark_price=mark_dec,
                adverse_snapshot=as_snap,
                toxicity_warning_threshold=as_cfg.toxicity_warning_threshold,
                side_pause_threshold=as_cfg.side_pause_threshold,
                critical_toxicity_threshold=as_cfg.critical_toxicity_threshold,
            )
            exec_engine.cancel_owner_orders(owner_id)

            if not decision.kill_switch_active and not decision.cancel_existing_quotes:
                qp = coord.strategy.generate_quotes(state, inv_mgr.inventory)
                quote_seq += 1
                from marketmaker.risk.engine import build_risk_adjusted_requests

                bid_req, ask_req = build_risk_adjusted_requests(
                    quote_pair=qp,
                    decision=decision,
                    owner_id=owner_id,
                    bid_order_id=f"{owner_id}-b-{state.step}-{quote_seq}",
                    ask_order_id=f"{owner_id}-a-{state.step}-{quote_seq}",
                    timestamp=state.timestamp,
                    tick_size=coord.strategy.config.tick_size,
                )
                quoted_bid = bid_req.price if bid_req is not None else None
                quoted_ask = ask_req.price if ask_req is not None else None
                if quoted_bid is not None and quoted_ask is not None:
                    quoted_spread = quoted_ask - quoted_bid

                for req in (bid_req, ask_req):
                    if req is not None:
                        res = exec_engine.execute_request(req)
                        _record_agent_trades(res.trades, state.step, mark_dec)

            risk_action = decision.primary_action
            limit_status = decision.limit_status
            toxicity = as_snap.toxicity_score
        else:
            # Fixed-spread baseline (observational tracking only, no adaptive risk gating).
            as_det.observe_market(state.step, mark_dec)
            exec_engine.cancel_owner_orders(owner_id)
            qp = baseline_mm.generate_quotes(state, inv_mgr.inventory)
            quote_seq += 1
            bid_req, ask_req = to_execution_requests(
                quote_pair=qp,
                owner_id=owner_id,
                bid_order_id=f"{owner_id}-b-{state.step}-{quote_seq}",
                ask_order_id=f"{owner_id}-a-{state.step}-{quote_seq}",
                timestamp=state.timestamp,
            )
            quoted_bid = bid_req.price
            quoted_ask = ask_req.price
            quoted_spread = quoted_ask - quoted_bid

            for req in (bid_req, ask_req):
                res = exec_engine.execute_request(req)
                _record_agent_trades(res.trades, state.step, mark_dec)

            limit_eval = inv_mgr.evaluate_limits(mark_dec)
            risk_action = RiskAction.NORMAL
            limit_status = limit_eval.status
            toxicity = as_det.snapshot().toxicity_score

        # Execute exogenous incoming market order flow against resting quotes.
        for flow_order in event.orders:
            flow_res = exec_engine.execute_order_flow(flow_order, owner_id="market_flow")
            _record_agent_trades(flow_res.trades, state.step, mark_dec)

        inv_snap = inv_mgr.snapshot(mark_dec)
        net_cash = inv_snap.cash - cumulative_fees
        net_realized = inv_snap.realized_pnl - cumulative_fees
        net_total_pnl = inv_snap.total_pnl - cumulative_fees
        net_equity = inv_snap.equity - cumulative_fees

        step_end = time.perf_counter()
        step_records.append(
            StepRecord(
                step=state.step,
                timestamp=state.timestamp,
                regime=state.regime.value,
                mid_price=mark_dec,
                cash=net_cash,
                inventory=inv_snap.inventory,
                realized_pnl=net_realized,
                unrealized_pnl=inv_snap.unrealized_pnl,
                total_pnl=net_total_pnl,
                equity=net_equity,
                gross_exposure=inv_snap.gross_exposure,
                inventory_utilization=inv_snap.inventory_utilization,
                quoted_bid=quoted_bid,
                quoted_ask=quoted_ask,
                quoted_spread=quoted_spread,
                risk_action=risk_action,
                limit_status=limit_status,
                toxicity_score=toxicity,
                cumulative_fees=cumulative_fees,
                step_latency_ms=(step_end - step_start) * 1000.0,
            )
        )

    total_runtime = max(1e-9, time.perf_counter() - run_start)
    latencies = np.asarray([s.step_latency_ms for s in step_records], dtype=np.float64)
    latency_metrics = LatencyMetrics(
        total_runtime_seconds=total_runtime,
        average_step_latency_ms=float(np.mean(latencies)) if len(latencies) else 0.0,
        p50_latency_ms=float(np.percentile(latencies, 50)) if len(latencies) else 0.0,
        p95_latency_ms=float(np.percentile(latencies, 95)) if len(latencies) else 0.0,
        p99_latency_ms=float(np.percentile(latencies, 99)) if len(latencies) else 0.0,
        steps_per_second=len(step_records) / total_runtime,
    )

    agent_orders = [o for o in book.all_orders() if o.owner_id == owner_id]
    order_summary = summarize_orders(agent_orders)

    perf_metrics = compute_performance_metrics(
        steps=step_records,
        trades=trade_records,
        order_summary=order_summary,
        markouts=as_det.history,
        initial_capital=config.initial_capital,
        dt_seconds=config.dt_seconds,
        annualization_steps_per_year=config.annualization_steps_per_year,
        fee_rate_bps=config.fee_rate_bps,
    )

    return SingleRunResult(
        split=split,
        scenario=scenario,
        seed=seed,
        strategy_name=strategy_name,
        metrics=perf_metrics,
        latency=latency_metrics,
        steps=tuple(step_records),
        trades=tuple(trade_records),
    )


def _mean_and_ci(values: Sequence[float]) -> tuple[float, float, float, float, float]:
    """Return (mean, median, std, ci_low, ci_high) using exact sample t-interval."""
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    mean_v = float(np.mean(arr))
    median_v = float(np.median(arr))
    if n < 2:
        return mean_v, median_v, 0.0, mean_v, mean_v
    std_v = float(np.std(arr, ddof=1))
    margin = _t_critical_95(n) * (std_v / math.sqrt(n))
    return mean_v, median_v, std_v, mean_v - margin, mean_v + margin


def aggregate_benchmark_runs(runs: Sequence[SingleRunResult]) -> tuple[
    tuple[AggregatedGroupMetrics, ...],
    tuple[PairedComparison, ...],
]:
    """Aggregate multi-seed performance metrics and paired comparisons."""
    grouped: dict[tuple[str, BenchmarkScenario, str], list[SingleRunResult]] = defaultdict(list)
    paired: dict[tuple[str, BenchmarkScenario, int], dict[str, SingleRunResult]] = defaultdict(dict)

    for run in runs:
        grouped[(run.split, run.scenario, run.strategy_name)].append(run)
        paired[(run.split, run.scenario, run.seed)][run.strategy_name] = run

    aggregates: list[AggregatedGroupMetrics] = []
    for (split, scenario, strategy_name), group in sorted(grouped.items()):
        pnls = [float(r.metrics.total_pnl) for r in group]
        mean_pnl, median_pnl, std_pnl, ci_low, ci_high = _mean_and_ci(pnls)
        sharpes = [r.metrics.sharpe_ratio_per_step for r in group if r.metrics.sharpe_ratio_per_step is not None]
        mean_sharpe = float(np.mean(sharpes)) if sharpes else None

        aggregates.append(
            AggregatedGroupMetrics(
                split=split,
                scenario=scenario,
                strategy_name=strategy_name,
                num_seeds=len(group),
                zero_fee_assumptions=group[0].metrics.zero_fee_assumptions,
                mean_pnl=mean_pnl,
                median_pnl=median_pnl,
                std_pnl=std_pnl,
                pnl_ci_95_low=ci_low,
                pnl_ci_95_high=ci_high,
                mean_sharpe_per_step=mean_sharpe,
                worst_drawdown_pct=max(r.metrics.max_drawdown_pct for r in group),
                worst_drawdown_abs=max(float(r.metrics.max_drawdown_abs) for r in group),
                mean_average_inventory=float(np.mean([r.metrics.average_inventory for r in group])),
                mean_abs_inventory=float(np.mean([r.metrics.average_abs_inventory for r in group])),
                total_risk_violations=sum(r.metrics.risk_violations for r in group),
                mean_risk_violations=float(np.mean([r.metrics.risk_violations for r in group])),
                mean_fill_rate=float(np.mean([r.metrics.fill_rate for r in group])),
                mean_steps_per_second=float(np.mean([r.latency.steps_per_second for r in group])),
                mean_p50_latency_ms=float(np.mean([r.latency.p50_latency_ms for r in group])),
                mean_p95_latency_ms=float(np.mean([r.latency.p95_latency_ms for r in group])),
                mean_p99_latency_ms=float(np.mean([r.latency.p99_latency_ms for r in group])),
            )
        )

    by_split_scenario: dict[tuple[str, BenchmarkScenario], list[tuple[SingleRunResult, SingleRunResult]]] = (
        defaultdict(list)
    )
    for (split, scenario, _seed), pair in sorted(paired.items()):
        if "adaptive" in pair and "fixed_baseline" in pair:
            by_split_scenario[(split, scenario)].append((pair["adaptive"], pair["fixed_baseline"]))

    comparisons: list[PairedComparison] = []
    for (split, scenario), pairs in sorted(by_split_scenario.items()):
        diffs = [float(ad.metrics.total_pnl - bl.metrics.total_pnl) for ad, bl in pairs]
        mean_d, _, std_d, ci_l, ci_h = _mean_and_ci(diffs)
        ad_wins = sum(1 for d in diffs if d > 0.0)
        bl_wins = sum(1 for d in diffs if d < 0.0)
        ties = sum(1 for d in diffs if d == 0.0)
        sig = len(diffs) >= 2 and (ci_l > 0.0 or ci_h < 0.0)
        comparisons.append(
            PairedComparison(
                split=split,
                scenario=scenario,
                num_seeds=len(pairs),
                mean_pnl_diff=mean_d,
                std_pnl_diff=std_d,
                paired_ci_95_low=ci_l,
                paired_ci_95_high=ci_h,
                adaptive_wins=ad_wins,
                baseline_wins=bl_wins,
                ties=ties,
                statistically_significant_95=sig,
            )
        )

    return tuple(aggregates), tuple(comparisons)


class BenchmarkRunner:
    """Runs controlled Baseline vs. Adaptive benchmarks across scenarios and seed splits."""

    def __init__(self, config: BenchmarkConfig | None = None) -> None:
        self._config = config or BenchmarkConfig()

    @property
    def config(self) -> BenchmarkConfig:
        """Return immutable ``BenchmarkConfig``."""
        return self._config

    def run_all(self) -> BenchmarkSuiteResult:
        """Run all configured scenarios across development and out-of-sample evaluation seeds."""
        runs: list[SingleRunResult] = []
        seed_splits = [
            ("development", self._config.dev_seeds),
            ("evaluation_oos", self._config.eval_seeds),
        ]

        for split, seeds in seed_splits:
            for scenario in self._config.scenarios:
                for seed in seeds:
                    # Generate strategy-independent events once before running either agent.
                    events = generate_scenario_events(scenario, seed, self._config)
                    for strategy_name in ("fixed_baseline", "adaptive"):
                        runs.append(
                            run_single_strategy_benchmark(
                                strategy_name=strategy_name,
                                events=events,
                                scenario=scenario,
                                seed=seed,
                                split=split,
                                config=self._config,
                            )
                        )

        aggregates, comparisons = aggregate_benchmark_runs(runs)
        return BenchmarkSuiteResult(
            config=self._config,
            runs=tuple(runs),
            aggregates=aggregates,
            paired_comparisons=comparisons,
        )


def export_benchmark_results(
    suite_result: BenchmarkSuiteResult,
    output_dir: Path,
) -> dict[str, Path]:
    """Serialize actual observed benchmark results to JSON and CSV files."""
    output_dir.mkdir(parents=True, exist_ok=True)

    summary_path = output_dir / "benchmark_summary.json"
    metrics_path = output_dir / "benchmark_metrics.csv"
    equity_path = output_dir / "benchmark_equity.csv"
    trades_path = output_dir / "benchmark_trades.csv"

    summary_payload = {
        "zero_fee_assumptions": suite_result.config.fee_rate_bps == Decimal("0"),
        "fee_rate_bps": str(suite_result.config.fee_rate_bps),
        "num_steps_per_run": suite_result.config.num_steps,
        "dt_seconds": suite_result.config.dt_seconds,
        "dev_seeds": list(suite_result.config.dev_seeds),
        "eval_seeds": list(suite_result.config.eval_seeds),
        "aggregates": [agg.model_dump(mode="json") for agg in suite_result.aggregates],
        "paired_comparisons": [cmp.model_dump(mode="json") for cmp in suite_result.paired_comparisons],
    }
    summary_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    metrics_rows = []
    equity_rows = []
    trade_rows = []

    for run in suite_result.runs:
        m = run.metrics
        lat = run.latency
        metrics_rows.append(
            {
                "split": run.split,
                "scenario": run.scenario.value,
                "seed": run.seed,
                "strategy_name": run.strategy_name,
                "num_steps": m.num_steps,
                "fee_rate_bps": str(m.fee_rate_bps),
                "zero_fee_assumptions": m.zero_fee_assumptions,
                "initial_capital": str(m.initial_capital),
                "final_equity": str(m.final_equity),
                "total_pnl": str(m.total_pnl),
                "realized_pnl": str(m.realized_pnl),
                "unrealized_pnl": str(m.unrealized_pnl),
                "total_transaction_costs": str(m.total_transaction_costs),
                "sharpe_ratio_per_step": m.sharpe_ratio_per_step,
                "max_drawdown_abs": str(m.max_drawdown_abs),
                "max_drawdown_pct": m.max_drawdown_pct,
                "trade_count": m.trade_count,
                "closing_trade_count": m.closing_trade_count,
                "win_rate": m.win_rate,
                "average_trade_pnl": str(m.average_trade_pnl),
                "average_inventory": m.average_inventory,
                "average_abs_inventory": m.average_abs_inventory,
                "max_abs_inventory": m.max_abs_inventory,
                "mean_gross_exposure": str(m.mean_gross_exposure),
                "mean_inventory_utilization": m.mean_inventory_utilization,
                "submitted_orders": m.submitted_orders,
                "executed_orders": m.executed_orders,
                "partially_filled_orders": m.partially_filled_orders,
                "cancelled_orders": m.cancelled_orders,
                "fill_rate": m.fill_rate,
                "average_quoted_spread": str(m.average_quoted_spread),
                "average_execution_spread": str(m.average_execution_spread),
                "evaluated_markouts": m.evaluated_markouts,
                "mean_markout": str(m.mean_markout),
                "adverse_markout_rate": m.adverse_markout_rate,
                "risk_violations": m.risk_violations,
                "kill_switch_triggered": m.kill_switch_triggered,
                "total_runtime_seconds": lat.total_runtime_seconds,
                "average_step_latency_ms": lat.average_step_latency_ms,
                "p50_latency_ms": lat.p50_latency_ms,
                "p95_latency_ms": lat.p95_latency_ms,
                "p99_latency_ms": lat.p99_latency_ms,
                "steps_per_second": lat.steps_per_second,
            }
        )

        for s in run.steps:
            equity_rows.append(
                {
                    "split": run.split,
                    "scenario": run.scenario.value,
                    "seed": run.seed,
                    "strategy_name": run.strategy_name,
                    "step": s.step,
                    "timestamp": s.timestamp,
                    "regime": s.regime,
                    "mid_price": str(s.mid_price),
                    "cash": str(s.cash),
                    "inventory": s.inventory,
                    "realized_pnl": str(s.realized_pnl),
                    "unrealized_pnl": str(s.unrealized_pnl),
                    "total_pnl": str(s.total_pnl),
                    "equity": str(s.equity),
                    "gross_exposure": str(s.gross_exposure),
                    "inventory_utilization": str(s.inventory_utilization),
                    "quoted_bid": str(s.quoted_bid) if s.quoted_bid is not None else "",
                    "quoted_ask": str(s.quoted_ask) if s.quoted_ask is not None else "",
                    "quoted_spread": str(s.quoted_spread) if s.quoted_spread is not None else "",
                    "risk_action": s.risk_action.value,
                    "limit_status": s.limit_status.value,
                    "toxicity_score": str(s.toxicity_score),
                    "cumulative_fees": str(s.cumulative_fees),
                    "step_latency_ms": s.step_latency_ms,
                }
            )

        for t in run.trades:
            trade_rows.append(
                {
                    "split": run.split,
                    "scenario": run.scenario.value,
                    "seed": run.seed,
                    "strategy_name": run.strategy_name,
                    "trade_id": t.trade_id,
                    "step": t.step,
                    "timestamp": t.timestamp,
                    "side": t.side.value,
                    "quantity": t.quantity,
                    "execution_price": str(t.execution_price),
                    "mid_price_at_fill": str(t.mid_price_at_fill),
                    "execution_spread": str(t.execution_spread),
                    "fee_paid": str(t.fee_paid),
                    "realized_pnl_delta": str(t.realized_pnl_delta),
                    "is_closing_trade": t.is_closing_trade,
                }
            )

    pd.DataFrame(metrics_rows).to_csv(metrics_path, index=False)
    pd.DataFrame(equity_rows).to_csv(equity_path, index=False)
    pd.DataFrame(trade_rows).to_csv(trades_path, index=False)

    return {
        "summary_json": summary_path,
        "metrics_csv": metrics_path,
        "equity_csv": equity_path,
        "trades_csv": trades_path,
    }

