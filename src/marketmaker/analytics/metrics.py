"""Quantitative performance, execution, and risk analytics for market-making simulations."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from marketmaker.market.models import OrderSide
from marketmaker.orderbook.models import Order, OrderStatus
from marketmaker.risk.models import MarkoutRecord, RiskAction, RiskLimitStatus


class StepRecord(BaseModel):
    """Per-step simulation state, accounting, quote, and latency snapshot."""

    model_config = ConfigDict(frozen=True)

    step: int = Field(..., ge=1)
    timestamp: float = Field(..., gt=0.0, allow_inf_nan=False)
    regime: str = Field(..., min_length=1)
    mid_price: Decimal = Field(..., gt=Decimal("0"))
    cash: Decimal
    inventory: int
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_pnl: Decimal
    equity: Decimal
    gross_exposure: Decimal = Field(..., ge=Decimal("0"))
    inventory_utilization: Decimal = Field(..., ge=Decimal("0"))
    quoted_bid: Decimal | None = None
    quoted_ask: Decimal | None = None
    quoted_spread: Decimal | None = None
    risk_action: RiskAction
    limit_status: RiskLimitStatus
    toxicity_score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    cumulative_fees: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    step_latency_ms: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)

    @field_validator(
        "mid_price",
        "cash",
        "realized_pnl",
        "unrealized_pnl",
        "total_pnl",
        "equity",
        "gross_exposure",
        "inventory_utilization",
        "toxicity_score",
        "cumulative_fees",
    )
    @classmethod
    def validate_finite_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Decimal field must be finite, got {value}.")
        return value


class TradeMetricRecord(BaseModel):
    """Executed fill record enriched with mark price, spread capture, fees, and closing P&L."""

    model_config = ConfigDict(frozen=True)

    trade_id: str = Field(..., min_length=1)
    step: int = Field(..., ge=1)
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False)
    side: OrderSide
    quantity: int = Field(..., gt=0)
    execution_price: Decimal = Field(..., gt=Decimal("0"))
    mid_price_at_fill: Decimal = Field(..., gt=Decimal("0"))
    execution_spread: Decimal = Field(..., ge=Decimal("0"))
    fee_paid: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    realized_pnl_delta: Decimal = Field(default=Decimal("0"))
    is_closing_trade: bool = False

    @field_validator(
        "execution_price",
        "mid_price_at_fill",
        "execution_spread",
        "fee_paid",
        "realized_pnl_delta",
    )
    @classmethod
    def validate_finite_trade_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Trade Decimal field must be finite, got {value}.")
        return value


class OrderExecutionSummary(BaseModel):
    """Exact order lifecycle summary derived from the OrderBook."""

    model_config = ConfigDict(frozen=True)

    submitted_orders: int = Field(..., ge=0)
    executed_orders: int = Field(..., ge=0)
    partially_filled_orders: int = Field(..., ge=0)
    cancelled_orders: int = Field(..., ge=0)
    active_orders: int = Field(..., ge=0)
    submitted_quantity: int = Field(..., ge=0)
    filled_quantity: int = Field(..., ge=0)


class PerformanceMetrics(BaseModel):
    """Comprehensive quantitative metrics computed strictly from observed simulation records.

    Notes on return frequency & annualization:
    - Step returns are simple equity returns over one discrete simulation step of
      duration ``dt_seconds`` (NOT assumed to equal one trading day).
    - ``sharpe_ratio_per_step`` is the unannualized sample Sharpe ratio of step
      returns (requires >= 2 finite return observations with strictly positive std).
    - ``sharpe_ratio_annualized`` scales ``sharpe_ratio_per_step`` by
      ``sqrt(annualization_steps_per_year)`` only when ``annualization_steps_per_year``
      is explicitly provided (> 0).
    - ``fill_rate`` measures execution volume ratio (filled / submitted quantity)
      and does NOT imply profitability.
    """

    model_config = ConfigDict(frozen=True)

    num_steps: int = Field(..., ge=0)
    dt_seconds: float = Field(..., gt=0.0, allow_inf_nan=False)
    annualization_steps_per_year: float | None = Field(default=None)
    fee_rate_bps: Decimal = Field(..., ge=Decimal("0"))
    zero_fee_assumptions: bool

    initial_capital: Decimal
    final_equity: Decimal
    total_pnl: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_transaction_costs: Decimal

    sharpe_ratio_per_step: float | None = None
    sharpe_ratio_annualized: float | None = None
    mean_step_return: float | None = None
    std_step_return: float | None = None

    max_drawdown_abs: Decimal = Field(..., ge=Decimal("0"))
    max_drawdown_pct: float = Field(..., ge=0.0)

    trade_count: int = Field(..., ge=0)
    closing_trade_count: int = Field(..., ge=0)
    winning_trades: int = Field(..., ge=0)
    win_rate: float = Field(..., ge=0.0, le=1.0)
    average_trade_pnl: Decimal

    average_inventory: float
    average_abs_inventory: float = Field(..., ge=0.0)
    max_abs_inventory: int = Field(..., ge=0)
    mean_gross_exposure: Decimal = Field(..., ge=Decimal("0"))
    max_gross_exposure: Decimal = Field(..., ge=Decimal("0"))
    mean_inventory_utilization: float = Field(..., ge=0.0)
    max_inventory_utilization: float = Field(..., ge=0.0)

    submitted_orders: int = Field(..., ge=0)
    executed_orders: int = Field(..., ge=0)
    partially_filled_orders: int = Field(..., ge=0)
    cancelled_orders: int = Field(..., ge=0)
    fill_rate: float = Field(..., ge=0.0, le=1.0)
    order_fill_rate: float = Field(..., ge=0.0, le=1.0)

    average_quoted_spread: Decimal = Field(..., ge=Decimal("0"))
    average_execution_spread: Decimal = Field(..., ge=Decimal("0"))

    evaluated_markouts: int = Field(..., ge=0)
    mean_markout: Decimal
    adverse_markout_rate: float = Field(..., ge=0.0, le=1.0)

    risk_violations: int = Field(..., ge=0)
    limit_breach_steps: int = Field(..., ge=0)
    kill_switch_triggered: bool = False


def summarize_orders(orders: Sequence[Order]) -> OrderExecutionSummary:
    """Summarize submitted, executed, partially filled, and cancelled orders."""
    submitted = len(orders)
    executed = 0
    partially_filled = 0
    cancelled = 0
    active = 0
    submitted_qty = 0
    filled_qty = 0

    for order in orders:
        submitted_qty += order.original_quantity
        filled_qty += order.filled_quantity
        if order.status == OrderStatus.FILLED:
            executed += 1
        elif order.status == OrderStatus.CANCELLED:
            cancelled += 1
            if order.filled_quantity > 0:
                partially_filled += 1
        elif order.status == OrderStatus.PARTIALLY_FILLED:
            partially_filled += 1
            active += 1
        else:
            active += 1

    return OrderExecutionSummary(
        submitted_orders=submitted,
        executed_orders=executed,
        partially_filled_orders=partially_filled,
        cancelled_orders=cancelled,
        active_orders=active,
        submitted_quantity=submitted_qty,
        filled_quantity=filled_qty,
    )


def compute_step_returns(
    equity_series: Sequence[Decimal],
    initial_capital: Decimal,
) -> list[float]:
    """Compute simple step-to-step equity returns, guarding zero/non-positive denominators."""
    if not equity_series:
        return []

    full_curve = [initial_capital, *equity_series]
    returns: list[float] = []
    for prev_eq, curr_eq in zip(full_curve, full_curve[1:]):
        if not prev_eq.is_finite() or not curr_eq.is_finite():
            raise ValueError("Equity series contains non-finite Decimal values.")
        if prev_eq <= Decimal("0"):
            continue
        ret = float((curr_eq - prev_eq) / prev_eq)
        if math.isfinite(ret):
            returns.append(ret)
    return returns


def compute_sharpe_ratio(
    step_returns: Sequence[float],
    annualization_steps_per_year: float | None = None,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute (mean_return, std_return, per_step_sharpe, annualized_sharpe).

    Returns ``None`` for Sharpe ratios when fewer than 2 finite observations exist
    or when sample standard deviation is zero / non-finite.
    """
    finite_returns = [float(r) for r in step_returns if math.isfinite(r)]
    if not finite_returns:
        return None, None, None, None

    arr = np.asarray(finite_returns, dtype=np.float64)
    mean_ret = float(np.mean(arr))
    if len(arr) < 2:
        return mean_ret, None, None, None

    std_ret = float(np.std(arr, ddof=1))
    if not math.isfinite(std_ret) or std_ret <= 1e-15:
        return mean_ret, 0.0 if math.isfinite(std_ret) else None, None, None

    sharpe_step = mean_ret / std_ret
    if not math.isfinite(sharpe_step):
        return mean_ret, std_ret, None, None

    sharpe_ann: float | None = None
    if annualization_steps_per_year is not None:
        if not math.isfinite(annualization_steps_per_year) or annualization_steps_per_year <= 0.0:
            raise ValueError(
                f"annualization_steps_per_year must be finite and > 0, got {annualization_steps_per_year}."
            )
        sharpe_ann = sharpe_step * math.sqrt(annualization_steps_per_year)

    return mean_ret, std_ret, sharpe_step, sharpe_ann


def compute_max_drawdown(
    equity_series: Sequence[Decimal],
    initial_capital: Decimal,
) -> tuple[Decimal, float]:
    """Compute (max_drawdown_abs, max_drawdown_pct) from the equity curve."""
    if not equity_series:
        return Decimal("0"), 0.0

    peak = initial_capital
    max_dd_abs = Decimal("0")
    max_dd_pct = 0.0

    for eq in equity_series:
        if not eq.is_finite():
            raise ValueError("Equity series contains non-finite value.")
        if eq > peak:
            peak = eq
        dd_abs = peak - eq
        if dd_abs > max_dd_abs:
            max_dd_abs = dd_abs
        if peak > Decimal("0"):
            dd_pct = float(dd_abs / peak)
            if math.isfinite(dd_pct) and dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

    return max(Decimal("0"), max_dd_abs), max(0.0, max_dd_pct)


def compute_performance_metrics(
    *,
    steps: Sequence[StepRecord],
    trades: Sequence[TradeMetricRecord],
    order_summary: OrderExecutionSummary,
    markouts: Sequence[MarkoutRecord],
    initial_capital: Decimal,
    dt_seconds: float = 1.0,
    annualization_steps_per_year: float | None = None,
    fee_rate_bps: Decimal = Decimal("0"),
) -> PerformanceMetrics:
    """Compute full performance, execution, and risk metrics from simulation records."""
    if not initial_capital.is_finite():
        raise ValueError("initial_capital must be finite.")
    if not fee_rate_bps.is_finite() or fee_rate_bps < Decimal("0"):
        raise ValueError("fee_rate_bps must be finite and >= 0.")
    if not math.isfinite(dt_seconds) or dt_seconds <= 0.0:
        raise ValueError("dt_seconds must be finite and > 0.")

    zero_fees = fee_rate_bps == Decimal("0")
    num_steps = len(steps)

    if num_steps == 0:
        final_equity = initial_capital
        total_pnl = Decimal("0")
        realized_pnl = Decimal("0")
        unrealized_pnl = Decimal("0")
        total_fees = Decimal("0")
        equity_series: list[Decimal] = []
    else:
        last_step = steps[-1]
        final_equity = last_step.equity
        total_pnl = last_step.total_pnl
        realized_pnl = last_step.realized_pnl
        unrealized_pnl = last_step.unrealized_pnl
        total_fees = last_step.cumulative_fees
        equity_series = [s.equity for s in steps]

    returns = compute_step_returns(equity_series, initial_capital)
    mean_ret, std_ret, sharpe_step, sharpe_ann = compute_sharpe_ratio(
        returns, annualization_steps_per_year=annualization_steps_per_year
    )
    max_dd_abs, max_dd_pct = compute_max_drawdown(equity_series, initial_capital)

    trade_count = len(trades)
    closing_trades = [t for t in trades if t.is_closing_trade]
    closing_count = len(closing_trades)
    winning_trades = sum(1 for t in closing_trades if (t.realized_pnl_delta - t.fee_paid) > Decimal("0"))
    win_rate = (winning_trades / closing_count) if closing_count > 0 else 0.0

    if trade_count > 0:
        avg_trade_pnl = (realized_pnl / Decimal(trade_count))
        avg_exec_spread = sum((t.execution_spread for t in trades), Decimal("0")) / Decimal(trade_count)
    else:
        avg_trade_pnl = Decimal("0")
        avg_exec_spread = Decimal("0")

    if num_steps > 0:
        avg_inv = sum(s.inventory for s in steps) / num_steps
        avg_abs_inv = sum(abs(s.inventory) for s in steps) / num_steps
        max_abs_inv = max(abs(s.inventory) for s in steps)
        mean_gross_exp = sum((s.gross_exposure for s in steps), Decimal("0")) / Decimal(num_steps)
        max_gross_exp = max(s.gross_exposure for s in steps)
        mean_inv_util = float(sum(s.inventory_utilization for s in steps) / Decimal(num_steps))
        max_inv_util = float(max(s.inventory_utilization for s in steps))

        quoted_spreads = [s.quoted_spread for s in steps if s.quoted_spread is not None]
        avg_quoted_spread = (
            sum(quoted_spreads, Decimal("0")) / Decimal(len(quoted_spreads))
            if quoted_spreads
            else Decimal("0")
        )

        limit_breach_steps = sum(
            1
            for s in steps
            if s.limit_status in {RiskLimitStatus.INVENTORY_LIMIT, RiskLimitStatus.LOSS_LIMIT}
        )
        risk_violations = sum(
            1
            for s in steps
            if s.limit_status in {RiskLimitStatus.INVENTORY_LIMIT, RiskLimitStatus.LOSS_LIMIT}
            or s.risk_action
            in {
                RiskAction.PAUSE_BUY,
                RiskAction.PAUSE_SELL,
                RiskAction.CANCEL_QUOTES,
                RiskAction.KILL_SWITCH,
            }
        )
        kill_switch_triggered = any(s.risk_action == RiskAction.KILL_SWITCH for s in steps)
    else:
        avg_inv = 0.0
        avg_abs_inv = 0.0
        max_abs_inv = 0
        mean_gross_exp = Decimal("0")
        max_gross_exp = Decimal("0")
        mean_inv_util = 0.0
        max_inv_util = 0.0
        avg_quoted_spread = Decimal("0")
        limit_breach_steps = 0
        risk_violations = 0
        kill_switch_triggered = False

    fill_rate = (
        min(1.0, order_summary.filled_quantity / order_summary.submitted_quantity)
        if order_summary.submitted_quantity > 0
        else 0.0
    )
    order_fill_rate = (
        min(
            1.0,
            (order_summary.executed_orders + order_summary.partially_filled_orders)
            / order_summary.submitted_orders,
        )
        if order_summary.submitted_orders > 0
        else 0.0
    )

    evaluated_markouts = len(markouts)
    if evaluated_markouts > 0:
        mean_markout = sum((m.markout for m in markouts), Decimal("0")) / Decimal(evaluated_markouts)
        adverse_markout_rate = sum(1 for m in markouts if m.is_adverse) / evaluated_markouts
    else:
        mean_markout = Decimal("0")
        adverse_markout_rate = 0.0

    return PerformanceMetrics(
        num_steps=num_steps,
        dt_seconds=dt_seconds,
        annualization_steps_per_year=annualization_steps_per_year,
        fee_rate_bps=fee_rate_bps,
        zero_fee_assumptions=zero_fees,
        initial_capital=initial_capital,
        final_equity=final_equity,
        total_pnl=total_pnl,
        realized_pnl=realized_pnl,
        unrealized_pnl=unrealized_pnl,
        total_transaction_costs=total_fees,
        sharpe_ratio_per_step=sharpe_step,
        sharpe_ratio_annualized=sharpe_ann,
        mean_step_return=mean_ret,
        std_step_return=std_ret,
        max_drawdown_abs=max_dd_abs,
        max_drawdown_pct=max_dd_pct,
        trade_count=trade_count,
        closing_trade_count=closing_count,
        winning_trades=winning_trades,
        win_rate=win_rate,
        average_trade_pnl=avg_trade_pnl,
        average_inventory=avg_inv,
        average_abs_inventory=avg_abs_inv,
        max_abs_inventory=max_abs_inv,
        mean_gross_exposure=mean_gross_exp,
        max_gross_exposure=max_gross_exp,
        mean_inventory_utilization=mean_inv_util,
        max_inventory_utilization=max_inv_util,
        submitted_orders=order_summary.submitted_orders,
        executed_orders=order_summary.executed_orders,
        partially_filled_orders=order_summary.partially_filled_orders,
        cancelled_orders=order_summary.cancelled_orders,
        fill_rate=fill_rate,
        order_fill_rate=order_fill_rate,
        average_quoted_spread=avg_quoted_spread,
        average_execution_spread=avg_exec_spread,
        evaluated_markouts=evaluated_markouts,
        mean_markout=mean_markout,
        adverse_markout_rate=adverse_markout_rate,
        risk_violations=risk_violations,
        limit_breach_steps=limit_breach_steps,
        kill_switch_triggered=kill_switch_triggered,
    )

