"""Unit tests for Stage 5 quantitative performance metrics and edge cases."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from marketmaker.analytics import (
    OrderExecutionSummary,
    StepRecord,
    TradeMetricRecord,
    compute_max_drawdown,
    compute_performance_metrics,
    compute_sharpe_ratio,
    compute_step_returns,
)
from marketmaker.market.models import OrderSide
from marketmaker.risk.models import MarkoutRecord, RiskAction, RiskLimitStatus

pytestmark = pytest.mark.unit


def _step(
    step: int,
    equity: str,
    total_pnl: str,
    realized: str = "0",
    unrealized: str = "0",
    inventory: int = 0,
    bid: str | None = "99.90",
    ask: str | None = "100.10",
    action: RiskAction = RiskAction.NORMAL,
    limit_status: RiskLimitStatus = RiskLimitStatus.NORMAL,
) -> StepRecord:
    """Create a valid StepRecord for unit testing."""
    bid_d = Decimal(bid) if bid is not None else None
    ask_d = Decimal(ask) if ask is not None else None
    spread_d = (ask_d - bid_d) if (bid_d is not None and ask_d is not None) else None
    return StepRecord(
        step=step,
        timestamp=float(step),
        regime="NORMAL",
        mid_price=Decimal("100.00"),
        cash=Decimal(equity),
        inventory=inventory,
        realized_pnl=Decimal(realized),
        unrealized_pnl=Decimal(unrealized),
        total_pnl=Decimal(total_pnl),
        equity=Decimal(equity),
        gross_exposure=Decimal(abs(inventory)) * Decimal("100.00"),
        inventory_utilization=Decimal(abs(inventory)) / Decimal("100"),
        quoted_bid=bid_d,
        quoted_ask=ask_d,
        quoted_spread=spread_d,
        risk_action=action,
        limit_status=limit_status,
        toxicity_score=Decimal("0.10"),
        cumulative_fees=Decimal("0"),
        step_latency_ms=0.1,
    )


def test_metrics_computation_accuracy() -> None:
    """Verify P&L, returns, Sharpe, drawdown, win rate, fill rate, markouts, and risk violations."""
    steps = [
        _step(1, "10100.00", "100.00", realized="100.00", inventory=10),
        _step(2, "9900.00", "-100.00", realized="100.00", unrealized="-200.00", inventory=20, action=RiskAction.PAUSE_BUY, limit_status=RiskLimitStatus.INVENTORY_LIMIT),
        _step(3, "10200.00", "200.00", realized="200.00", inventory=0),
    ]
    trades = [
        TradeMetricRecord(
            trade_id="t1",
            step=1,
            timestamp=1.0,
            side=OrderSide.BUY,
            quantity=10,
            execution_price=Decimal("99.90"),
            mid_price_at_fill=Decimal("100.00"),
            execution_spread=Decimal("0.20"),
            fee_paid=Decimal("1.00"),
            realized_pnl_delta=Decimal("0"),
            is_closing_trade=False,
        ),
        TradeMetricRecord(
            trade_id="t2",
            step=3,
            timestamp=3.0,
            side=OrderSide.SELL,
            quantity=10,
            execution_price=Decimal("100.20"),
            mid_price_at_fill=Decimal("100.00"),
            execution_spread=Decimal("0.40"),
            fee_paid=Decimal("1.00"),
            realized_pnl_delta=Decimal("200.00"),
            is_closing_trade=True,
        ),
    ]
    order_summary = OrderExecutionSummary(
        submitted_orders=4,
        executed_orders=1,
        partially_filled_orders=1,
        cancelled_orders=2,
        active_orders=0,
        submitted_quantity=40,
        filled_quantity=20,
    )
    markouts = [
        MarkoutRecord(
            trade_id="t1",
            side=OrderSide.BUY,
            quantity=10,
            fill_step=1,
            evaluated_step=3,
            mid_price_at_fill=Decimal("100.00"),
            future_mid_price=Decimal("99.50"),
            markout=Decimal("-0.50"),
            is_adverse=True,
        ),
        MarkoutRecord(
            trade_id="t2",
            side=OrderSide.SELL,
            quantity=10,
            fill_step=1,
            evaluated_step=3,
            mid_price_at_fill=Decimal("100.00"),
            future_mid_price=Decimal("99.00"),
            markout=Decimal("1.00"),
            is_adverse=False,
        ),
    ]

    metrics = compute_performance_metrics(
        steps=steps,
        trades=trades,
        order_summary=order_summary,
        markouts=markouts,
        initial_capital=Decimal("10000.00"),
        dt_seconds=1.0,
        annualization_steps_per_year=252.0 * 23400.0,
        fee_rate_bps=Decimal("1.0"),
    )

    assert metrics.total_pnl == Decimal("200.00")
    assert metrics.realized_pnl == Decimal("200.00")
    assert metrics.unrealized_pnl == Decimal("0")
    assert metrics.zero_fee_assumptions is False
    # Peak equity 10100.00 -> trough 9900.00 => drawdown 200.00 (200 / 10100)
    assert metrics.max_drawdown_abs == Decimal("200.00")
    assert metrics.max_drawdown_pct == pytest.approx(200.0 / 10100.0)
    assert metrics.closing_trade_count == 1
    assert metrics.winning_trades == 1
    assert metrics.win_rate == pytest.approx(1.0)
    assert metrics.average_trade_pnl == Decimal("100.00")
    assert metrics.fill_rate == pytest.approx(0.5)
    assert metrics.order_fill_rate == pytest.approx(0.5)
    assert metrics.average_quoted_spread == Decimal("0.20")
    assert metrics.average_execution_spread == Decimal("0.30")
    assert metrics.mean_markout == Decimal("0.25")
    assert metrics.adverse_markout_rate == pytest.approx(0.5)
    assert metrics.risk_violations == 1
    assert metrics.limit_breach_steps == 1
    assert metrics.sharpe_ratio_per_step is not None
    assert metrics.sharpe_ratio_annualized == pytest.approx(
        metrics.sharpe_ratio_per_step * math.sqrt(252.0 * 23400.0)
    )


def test_empty_data_zero_denominators_and_insufficient_observations() -> None:
    """Empty inputs, single step, zero variance, and zero denominators never crash or produce NaN."""
    empty_summary = OrderExecutionSummary(
        submitted_orders=0,
        executed_orders=0,
        partially_filled_orders=0,
        cancelled_orders=0,
        active_orders=0,
        submitted_quantity=0,
        filled_quantity=0,
    )
    empty_metrics = compute_performance_metrics(
        steps=[],
        trades=[],
        order_summary=empty_summary,
        markouts=[],
        initial_capital=Decimal("0"),
        fee_rate_bps=Decimal("0"),
    )
    assert empty_metrics.zero_fee_assumptions is True
    assert empty_metrics.sharpe_ratio_per_step is None
    assert empty_metrics.sharpe_ratio_annualized is None
    assert empty_metrics.max_drawdown_abs == Decimal("0")
    assert empty_metrics.max_drawdown_pct == 0.0
    assert empty_metrics.fill_rate == 0.0
    assert empty_metrics.win_rate == 0.0

    # Zero-variance returns -> Sharpe is None (not NaN/inf).
    mean_r, std_r, sh_step, sh_ann = compute_sharpe_ratio([0.0, 0.0, 0.0], annualization_steps_per_year=100.0)
    assert mean_r == 0.0
    assert std_r == 0.0
    assert sh_step is None
    assert sh_ann is None

    # Single observation -> Sharpe is None.
    _, std_1, sh_1, _ = compute_sharpe_ratio([0.01])
    assert std_1 is None
    assert sh_1 is None

    # Non-positive equity denominators skipped gracefully.
    assert compute_step_returns([Decimal("100")], Decimal("0")) == []
    assert compute_max_drawdown([], Decimal("10000")) == (Decimal("0"), 0.0)


def test_nan_and_infinity_rejected() -> None:
    """Non-finite values are strictly rejected by analytics validators and helpers."""
    with pytest.raises(ValueError):
        compute_step_returns([Decimal("NaN")], Decimal("10000"))

    with pytest.raises(ValueError):
        compute_max_drawdown([Decimal("Infinity")], Decimal("10000"))

    with pytest.raises(ValueError):
        compute_sharpe_ratio([0.01, 0.02], annualization_steps_per_year=float("nan"))

    with pytest.raises(ValueError):
        compute_performance_metrics(
            steps=[],
            trades=[],
            order_summary=OrderExecutionSummary(
                submitted_orders=0,
                executed_orders=0,
                partially_filled_orders=0,
                cancelled_orders=0,
                active_orders=0,
                submitted_quantity=0,
                filled_quantity=0,
            ),
            markouts=[],
            initial_capital=Decimal("10000"),
            dt_seconds=float("inf"),
        )

