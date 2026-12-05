"""Invariant tests for RiskDecisionEngine, limit gating, kill switch, and no look-ahead."""

from __future__ import annotations

from decimal import Decimal

import pytest

from marketmaker.market import MarketSimulationConfig, MarketSimulator, MarketState, OrderSide
from marketmaker.orderbook import ExecutionEngine, OrderBook, OrderBookConfig
from marketmaker.risk import (
    AdverseSelectionConfig,
    AdverseSelectionDetector,
    InventoryConfig,
    InventoryManager,
    RiskAction,
    RiskDecisionConfig,
    RiskDecisionEngine,
    RiskManagedAgentCoordinator,
)
from marketmaker.strategy import MarketMaker, MarketMakingConfig

pytestmark = pytest.mark.invariant


def _run_coordinated_simulation(
    seed: int = 42,
    num_steps: int = 200,
    max_abs_inventory: int = 25,
    max_gross_exposure: str = "3000.00",
    max_loss_limit: str = "150.00",
    override_future_after_step: int | None = None,
) -> tuple[list, RiskManagedAgentCoordinator, ExecutionEngine]:
    """Run deterministic Stage 1+2+3+4 loop and return per-step logs and components."""
    tick = Decimal("0.01")
    sim = MarketSimulator(MarketSimulationConfig(seed=seed, initial_price=100.0))
    engine = ExecutionEngine(OrderBook(OrderBookConfig(tick_size=tick)))

    strategy = MarketMaker(MarketMakingConfig(tick_size=tick, quote_size=10))
    inv_mgr = InventoryManager(
        InventoryConfig(
            owner_id="mm_agent",
            max_abs_inventory=max_abs_inventory,
            max_gross_exposure=Decimal(max_gross_exposure),
            max_loss_limit=Decimal(max_loss_limit),
        )
    )
    as_cfg = AdverseSelectionConfig(markout_horizon_steps=4, rolling_window=15)
    as_det = AdverseSelectionDetector(as_cfg, owner_id="mm_agent")
    risk_eng = RiskDecisionEngine(RiskDecisionConfig(tick_size=tick))
    coord = RiskManagedAgentCoordinator(strategy, inv_mgr, as_det, risk_eng)

    events = sim.run(num_steps=num_steps)
    step_records = []

    for idx, event in enumerate(events):
        # Optional test hook: perturb future steps after cutoff to prove zero look-ahead.
        mid_val = event.mid_price
        if override_future_after_step is not None and event.step > override_future_after_step:
            mid_val = event.mid_price * 1.5

        state = MarketState(
            step=event.step,
            timestamp=event.timestamp,
            mid_price=mid_val,
            volatility=event.volatility,
            drift=event.drift,
            regime=event.regime,
        )
        cycle = coord.step_quote_and_execute(state, engine)

        # Execute simulated market order flow against resting agent quotes.
        for flow_order in event.orders:
            flow_res = engine.execute_order_flow(flow_order, owner_id="market_flow")
            coord.record_trades(
                flow_res.trades,
                execution_engine=engine,
                step=state.step,
                mid_price=Decimal(str(state.mid_price)),
            )

        step_records.append(
            (
                cycle.risk_decision,
                inv_mgr.snapshot(Decimal(str(state.mid_price))),
                as_det.snapshot(),
                [o for o in engine.order_book.active_orders() if o.owner_id == "mm_agent"],
            )
        )

    return step_records, coord, engine


def test_risk_invariants_across_seeded_stress_run() -> None:
    """Verify limits on new orders, kill switch, cancellations, horizon, and determinism."""
    records_a, coord_a, engine_a = _run_coordinated_simulation(seed=42, num_steps=200)
    records_b, coord_b, _ = _run_coordinated_simulation(seed=42, num_steps=200)

    # 1. Exact determinism.
    assert records_a == records_b

    kill_switch_seen = False
    for decision, inv_snap, as_snap, active_mm_orders in records_a:
        # 2. Newly accepted resting strategy orders can NEVER exceed remaining headroom.
        bid_qty = sum(o.remaining_quantity for o in active_mm_orders if o.side == OrderSide.BUY)
        ask_qty = sum(o.remaining_quantity for o in active_mm_orders if o.side == OrderSide.SELL)
        assert inv_snap.inventory + bid_qty <= coord_a.inventory_manager.config.max_abs_inventory
        assert inv_snap.inventory - ask_qty >= -coord_a.inventory_manager.config.max_abs_inventory
        assert (
            Decimal(abs(inv_snap.inventory + bid_qty)) * inv_snap.mark_price
            <= coord_a.inventory_manager.config.max_gross_exposure
            or bid_qty == 0
        )
        assert (
            Decimal(abs(inv_snap.inventory - ask_qty)) * inv_snap.mark_price
            <= coord_a.inventory_manager.config.max_gross_exposure
            or ask_qty == 0
        )

        # 3. Kill switch / cancel quotes leave zero active quotes and stay latched.
        if decision.primary_action == RiskAction.KILL_SWITCH:
            kill_switch_seen = True
            assert decision.allow_bid is False
            assert decision.allow_ask is False
            assert decision.cancel_existing_quotes is True
            assert active_mm_orders == []
        if kill_switch_seen:
            assert decision.kill_switch_active is True
            assert active_mm_orders == []

    # 4. Markout horizon enforcement across entire history.
    horizon = coord_a.adverse_detector.config.markout_horizon_steps
    for record in coord_a.adverse_detector.history:
        assert record.evaluated_step >= record.fill_step + horizon

    # 5. No look-ahead bias: changing future prices after step 60 cannot change steps 1..60.
    records_perturbed, _, _ = _run_coordinated_simulation(
        seed=42, num_steps=120, override_future_after_step=60
    )
    assert records_a[:60] == records_perturbed[:60]


def test_kill_switch_triggers_and_cancels_resting_quotes_on_loss_breach() -> None:
    """LOSS_LIMIT triggers KILL_SWITCH, cancels active quotes, and blocks subsequent quoting."""
    tick = Decimal("0.01")
    engine = ExecutionEngine(OrderBook(OrderBookConfig(tick_size=tick)))
    strategy = MarketMaker(MarketMakingConfig(tick_size=tick, quote_size=10))
    inv_mgr = InventoryManager(
        InventoryConfig(
            owner_id="mm_agent",
            max_abs_inventory=100,
            max_gross_exposure=Decimal("20000.00"),
            max_loss_limit=Decimal("50.00"),
        )
    )
    as_det = AdverseSelectionDetector(AdverseSelectionConfig(), owner_id="mm_agent")
    risk_eng = RiskDecisionEngine(RiskDecisionConfig(tick_size=tick))
    coord = RiskManagedAgentCoordinator(strategy, inv_mgr, as_det, risk_eng)

    # Step 1: places resting bid/ask at mid=100.00.
    s1 = MarketState(step=1, timestamp=1.0, mid_price=100.0, volatility=0.2, drift=0.0, regime="NORMAL")
    c1 = coord.step_quote_and_execute(s1, engine)
    assert c1.risk_decision.primary_action == RiskAction.NORMAL
    assert len([o for o in engine.order_book.active_orders() if o.owner_id == "mm_agent"]) == 2

    # Simulate an adverse fill: mm buys 10 @ 100.00, then price crashes to 94.00 (-60 loss > 50 limit).
    inv_mgr.process_fill("loss-fill", OrderSide.BUY, Decimal("100.00"), 10, 1.5)
    s2 = MarketState(step=2, timestamp=2.0, mid_price=94.0, volatility=0.2, drift=0.0, regime="HIGH_VOLATILITY")
    c2 = coord.step_quote_and_execute(s2, engine)

    assert c2.risk_decision.primary_action == RiskAction.KILL_SWITCH
    assert c2.risk_decision.kill_switch_active is True
    assert c2.risk_decision.cancel_existing_quotes is True
    assert len(c2.cancelled_orders) == 2
    assert c2.submitted_requests == ()
    assert [o for o in engine.order_book.active_orders() if o.owner_id == "mm_agent"] == []

    # Step 3: even if price recovers to 105.00, latched kill switch remains halted.
    s3 = MarketState(step=3, timestamp=3.0, mid_price=105.0, volatility=0.2, drift=0.0, regime="NORMAL")
    c3 = coord.step_quote_and_execute(s3, engine)
    assert c3.risk_decision.primary_action == RiskAction.KILL_SWITCH
    assert c3.submitted_requests == ()

