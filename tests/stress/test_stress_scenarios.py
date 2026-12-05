"""Stage 7 Deterministic Stress Tests across Regimes, Limits, Kill Switch, and High-Frequency Flow."""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pytest

from marketmaker.analytics import BenchmarkConfig, BenchmarkScenario, generate_scenario_events, run_single_strategy_benchmark
from marketmaker.market import MarketState, OrderSide
from marketmaker.orderbook import ExecutionEngine, ExecutionRequest, OrderBook, OrderBookConfig, OrderStatus, OrderType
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
from marketmaker.strategy import MarketMaker, MarketMakingConfig

pytestmark = pytest.mark.stress


@pytest.mark.parametrize(
    "scenario",
    [
        BenchmarkScenario.NORMAL,
        BenchmarkScenario.TRENDING,
        BenchmarkScenario.HIGH_VOLATILITY,
        BenchmarkScenario.TOXIC_ORDER_FLOW,
        BenchmarkScenario.STRESS_MARKET,
    ],
)
def test_stress_all_five_market_scenarios_preserve_invariants(scenario: BenchmarkScenario) -> None:
    """All 5 benchmark stress regimes maintain accounting, exposure, and limit invariants."""
    cfg = BenchmarkConfig(
        num_steps=180,
        fee_rate_bps=Decimal("1.0"),
        inventory_config=InventoryConfig(
            owner_id="mm_agent",
            initial_cash=Decimal("10000.00"),
            max_abs_inventory=35,
            max_gross_exposure=Decimal("5000.00"),
            max_loss_limit=Decimal("300.00"),
        ),
    )
    events = generate_scenario_events(scenario, seed=2026, config=cfg)
    result = run_single_strategy_benchmark(
        strategy_name="adaptive",
        events=events,
        scenario=scenario,
        seed=2026,
        split="stress",
        config=cfg,
    )

    assert len(result.steps) == 180
    assert result.metrics.max_abs_inventory <= cfg.inventory_config.max_abs_inventory
    kill_triggered = False
    for step in result.steps:
        assert step.mid_price > Decimal("0")
        assert abs(step.total_pnl - (step.realized_pnl + step.unrealized_pnl)) < Decimal("1e-10")
        assert abs(step.equity - (cfg.initial_capital + step.total_pnl)) < Decimal("1e-10")
        if step.risk_action == RiskAction.KILL_SWITCH:
            kill_triggered = True
        if kill_triggered:
            assert step.risk_action == RiskAction.KILL_SWITCH
            assert step.quoted_bid is None and step.quoted_ask is None


def test_stress_sudden_upward_and_downward_shocks_inventory_and_loss_limits() -> None:
    """Sudden price shocks, inventory caps, loss-limit breaches, and kill switch hold strictly."""
    tick = Decimal("0.01")
    book = OrderBook(OrderBookConfig(tick_size=tick))
    engine = ExecutionEngine(book)
    strategy = MarketMaker(MarketMakingConfig(tick_size=tick, quote_size=8))
    inv_mgr = InventoryManager(
        InventoryConfig(
            owner_id="mm_agent",
            initial_cash=Decimal("10000.00"),
            max_abs_inventory=12,
            max_gross_exposure=Decimal("2000.00"),
            max_loss_limit=Decimal("120.00"),
        )
    )
    as_det = AdverseSelectionDetector(AdverseSelectionConfig(markout_horizon_steps=2), owner_id="mm_agent")
    risk_eng = RiskDecisionEngine(RiskDecisionConfig(tick_size=tick))
    coord = RiskManagedAgentCoordinator(strategy, inv_mgr, as_det, risk_eng)

    # Phase 1: Heavy one-sided selling hits our bids until max_abs_inventory=12 is reached.
    for step in range(1, 8):
        state = MarketState(step=step, timestamp=float(step), mid_price=100.0, volatility=0.3, drift=0.0, regime="HIGH_VOLATILITY")
        cycle = coord.step_quote_and_execute(state, engine)

        active_mm = [o for o in book.active_orders() if o.owner_id == "mm_agent"]
        bid_qty = sum(o.remaining_quantity for o in active_mm if o.side == OrderSide.BUY)
        assert inv_mgr.inventory + bid_qty <= 12

        if cycle.risk_decision.allow_bid:
            res = engine.execute_request(
                ExecutionRequest(
                    order_id=f"dump-{step}",
                    owner_id="adversary",
                    side=OrderSide.SELL,
                    order_type=OrderType.MARKET,
                    quantity=10,
                    timestamp=float(step),
                )
            )
            coord.record_trades(res.trades, engine, step=step, mid_price=Decimal("100.0"))

    assert inv_mgr.inventory == 12
    dec_at_cap = risk_eng.evaluate(inv_mgr, Decimal("100.0"), as_det.snapshot())
    assert dec_at_cap.limit_status == RiskLimitStatus.INVENTORY_LIMIT
    assert dec_at_cap.allow_bid is False
    assert dec_at_cap.allow_ask is True  # Unwind remains allowed!

    # Phase 2: Sudden downward shock from 100.0 -> 88.0 breaches max_loss_limit (-144 <= -120).
    shock_state = MarketState(step=8, timestamp=8.0, mid_price=88.0, volatility=1.5, drift=-5.0, regime="HIGH_VOLATILITY")
    shock_cycle = coord.step_quote_and_execute(shock_state, engine)

    assert shock_cycle.risk_decision.primary_action == RiskAction.KILL_SWITCH
    assert shock_cycle.risk_decision.kill_switch_active is True
    assert shock_cycle.submitted_requests == ()
    assert [o for o in book.active_orders() if o.owner_id == "mm_agent"] == []

    # Phase 3: Sudden upward shock to 115.0 still keeps latched KILL_SWITCH active.
    rebound_state = MarketState(step=9, timestamp=9.0, mid_price=115.0, volatility=1.5, drift=5.0, regime="HIGH_VOLATILITY")
    rebound_cycle = coord.step_quote_and_execute(rebound_state, engine)
    assert rebound_cycle.risk_decision.primary_action == RiskAction.KILL_SWITCH
    assert rebound_cycle.submitted_requests == ()


def test_stress_repeated_orders_partial_fills_and_inventory_reversals() -> None:
    """1,200+ rapid order submissions, partial fills, and zero-crossing reversals keep exact conservation."""
    rng = np.random.default_rng(seed=909)
    tick = Decimal("0.01")
    book = OrderBook(OrderBookConfig(tick_size=tick))
    engine = ExecutionEngine(book)
    initial_cash = Decimal("25000.00")
    inv_mgr = InventoryManager(
        InventoryConfig(
            owner_id="mm_agent",
            initial_cash=initial_cash,
            max_abs_inventory=5000,
            max_gross_exposure=Decimal("1000000"),
            max_loss_limit=Decimal("100000"),
        )
    )

    reversals_seen = 0
    partial_fills_seen = 0
    prev_sign = 0

    for i in range(1, 401):
        ts = float(i)
        mid = Decimal("100.00") + Decimal(str(round(float(rng.normal(0.0, 0.5)), 2)))
        mid = max(Decimal("50.00"), mid)

        # Agent posts staggered multi-unit quotes.
        engine.cancel_owner_orders("mm_agent")
        engine.execute_request(
            ExecutionRequest(
                order_id=f"mm-b-{i}",
                owner_id="mm_agent",
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT,
                quantity=15,
                price=mid - Decimal("0.05"),
                timestamp=ts,
            )
        )
        engine.execute_request(
            ExecutionRequest(
                order_id=f"mm-a-{i}",
                owner_id="mm_agent",
                side=OrderSide.SELL,
                order_type=OrderType.LIMIT,
                quantity=15,
                price=mid + Decimal("0.05"),
                timestamp=ts,
            )
        )

        # Two rapid asymmetric sweeps per step forcing partial fills and inventory reversals.
        burst_side = OrderSide.BUY if (i // 25) % 2 == 0 else OrderSide.SELL
        for j in range(2):
            qty = int(rng.integers(3, 12))
            res = engine.execute_request(
                ExecutionRequest(
                    order_id=f"sweep-{i}-{j}",
                    owner_id="fast_flow",
                    side=burst_side,
                    order_type=OrderType.MARKET,
                    quantity=qty,
                    timestamp=ts,
                )
            )
            for trade in res.trades:
                inv_mgr.process_trade(trade, book)
                buy_o = book.get_order(trade.buy_order_id)
                sell_o = book.get_order(trade.sell_order_id)
                if buy_o.status == OrderStatus.PARTIALLY_FILLED or sell_o.status == OrderStatus.PARTIALLY_FILLED:
                    partial_fills_seen += 1

        curr_sign = 1 if inv_mgr.inventory > 0 else (-1 if inv_mgr.inventory < 0 else 0)
        if prev_sign != 0 and curr_sign != 0 and curr_sign != prev_sign:
            reversals_seen += 1
        if curr_sign != 0:
            prev_sign = curr_sign

        snap = inv_mgr.snapshot(mid)
        assert abs(snap.total_pnl - (snap.realized_pnl + snap.unrealized_pnl)) < Decimal("1e-10")
        assert abs(snap.equity - (initial_cash + snap.total_pnl)) < Decimal("1e-10")

        # LOB non-crossed and quantity conservation checks.
        if book.best_bid() is not None and book.best_ask() is not None:
            assert book.best_bid() < book.best_ask()

    assert len(book.all_orders()) >= 1200
    assert partial_fills_seen > 0
    assert reversals_seen > 0

