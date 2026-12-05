"""Unit tests for AdverseSelectionDetector post-trade markouts, EWMA, and no look-ahead."""

from __future__ import annotations

from decimal import Decimal

import pytest

from marketmaker.market.models import OrderSide
from marketmaker.orderbook import ExecutionEngine, ExecutionRequest, OrderType
from marketmaker.risk import AdverseSelectionConfig, AdverseSelectionDetector, LookAheadError

pytestmark = pytest.mark.unit


def test_both_side_markouts_and_horizon_no_lookahead() -> None:
    """Markouts obey side_sign*(future_mid - fill_mid) and do not finalize before horizon."""
    cfg = AdverseSelectionConfig(markout_horizon_steps=3, rolling_window=10)
    detector = AdverseSelectionDetector(cfg, owner_id="mm")

    # BUY at step 1, mid=100.00 (target_step=4)
    # SELL at step 2, mid=100.00 (target_step=5)
    detector.record_fill("t-buy", OrderSide.BUY, 10, fill_step=1, fill_timestamp=1.0, mid_price_at_fill=Decimal("100.00"))
    detector.record_fill("t-sell", OrderSide.SELL, 10, fill_step=2, fill_timestamp=2.0, mid_price_at_fill=Decimal("100.00"))

    # Steps 2 and 3 are before target_step=4: zero finalized markouts yet!
    assert detector.observe_market(2, Decimal("99.00")) == []
    assert detector.observe_market(3, Decimal("98.00")) == []
    snap_early = detector.snapshot()
    assert snap_early.pending_count == 2
    assert snap_early.evaluated_count == 0
    assert snap_early.toxicity_score == Decimal("0")

    # Step 4 finalizes t-buy: +1 * (99.20 - 100.00) = -0.80 (adverse!)
    eval_4 = detector.observe_market(4, Decimal("99.20"))
    assert len(eval_4) == 1
    assert eval_4[0].trade_id == "t-buy"
    assert eval_4[0].markout == Decimal("-0.80")
    assert eval_4[0].is_adverse is True

    # Step 5 finalizes t-sell: -1 * (99.50 - 100.00) = +0.50 (favorable!)
    eval_5 = detector.observe_market(5, Decimal("99.50"))
    assert len(eval_5) == 1
    assert eval_5[0].trade_id == "t-sell"
    assert eval_5[0].markout == Decimal("0.50")
    assert eval_5[0].is_adverse is False


def test_rolling_statistics_ewma_and_sustained_toxicity() -> None:
    """Verify rolling window eviction, exact EWMA update, and sustained toxicity detection."""
    cfg = AdverseSelectionConfig(
        markout_horizon_steps=1,
        rolling_window=3,
        ewma_alpha=Decimal("0.5"),
        markout_scale=Decimal("0.50"),
        min_samples_for_toxicity=3,
        sustained_adverse_streak=3,
    )
    detector = AdverseSelectionDetector(cfg)

    # Fill 1 (step 0 -> step 1): favorable +0.40
    detector.record_fill("f1", OrderSide.BUY, 5, 0, 0.0, Decimal("100.00"))
    detector.observe_market(1, Decimal("100.40"))
    assert detector.snapshot().ewma_markout == Decimal("0.40")

    # Fill 2 (step 1 -> step 2): adverse -0.60 -> ewma = 0.5*(-0.60) + 0.5*(0.40) = -0.10
    detector.record_fill("f2", OrderSide.BUY, 5, 1, 1.0, Decimal("100.40"))
    detector.observe_market(2, Decimal("99.80"))
    assert detector.snapshot().ewma_markout == Decimal("-0.10")

    # Fill 3 (step 2 -> step 3): adverse -0.50 -> ewma = 0.5*(-0.50) + 0.5*(-0.10) = -0.30
    detector.record_fill("f3", OrderSide.BUY, 5, 2, 2.0, Decimal("99.80"))
    detector.observe_market(3, Decimal("99.30"))

    # Fill 4 (step 3 -> step 4): adverse -0.50 -> rolling window of 3 holds [f2, f3, f4], all adverse!
    detector.record_fill("f4", OrderSide.BUY, 5, 3, 3.0, Decimal("99.30"))
    detector.observe_market(4, Decimal("98.80"))

    snap = detector.snapshot()
    assert snap.evaluated_count == 4
    assert snap.rolling_count == 3
    assert snap.adverse_frequency == Decimal("1")
    assert snap.consecutive_adverse_count == 3
    assert snap.sustained_toxicity is True
    assert snap.buy_toxicity_score > Decimal("0.75")
    assert snap.sell_toxicity_score == Decimal("0")


def test_delayed_observations_backward_step_rejection_and_readonly_book() -> None:
    """Delayed step jumps finalize matured fills; backward steps raise LookAheadError."""
    cfg = AdverseSelectionConfig(markout_horizon_steps=2)
    detector = AdverseSelectionDetector(cfg, owner_id="mm")

    engine = ExecutionEngine()
    engine.execute_request(
        ExecutionRequest(
            order_id="mm-b1",
            owner_id="mm",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=5,
            price=Decimal("100.00"),
            timestamp=1.0,
        )
    )
    res = engine.execute_request(
        ExecutionRequest(
            order_id="flow-s1",
            owner_id="flow",
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=5,
            timestamp=1.0,
        )
    )
    pre_orders = engine.order_book.all_orders()
    assert detector.record_trade(res.trades[0], engine.order_book, fill_step=1, mid_price_at_fill=Decimal("100.00")) is True
    # Duplicate trade ignored.
    assert detector.record_trade(res.trades[0], engine.order_book, fill_step=1, mid_price_at_fill=Decimal("100.00")) is False
    assert engine.order_book.all_orders() == pre_orders

    # Jump directly from step 1 to step 10 (delayed observation).
    evaluated = detector.observe_market(10, Decimal("99.00"))
    assert len(evaluated) == 1
    assert evaluated[0].evaluated_step == 10
    assert evaluated[0].markout == Decimal("-1.00")

    with pytest.raises(LookAheadError):
        detector.observe_market(9, Decimal("99.00"))

    with pytest.raises(LookAheadError):
        detector.record_fill("late", OrderSide.BUY, 1, fill_step=8, fill_timestamp=8.0, mid_price_at_fill=Decimal("99.00"))


def test_adverse_selection_determinism() -> None:
    """Identical fill and market observation streams yield identical snapshots."""
    def run_sequence() -> tuple:
        det = AdverseSelectionDetector(AdverseSelectionConfig(markout_horizon_steps=2))
        for step in range(1, 15):
            mid = Decimal("100.00") - Decimal(step) * Decimal("0.10")
            det.observe_market(step, mid)
            det.record_fill(f"t-{step}", OrderSide.BUY, 5, step, float(step), mid)
        return det.history, det.snapshot()

    hist_a, snap_a = run_sequence()
    hist_b, snap_b = run_sequence()
    assert hist_a == hist_b
    assert snap_a == snap_b

