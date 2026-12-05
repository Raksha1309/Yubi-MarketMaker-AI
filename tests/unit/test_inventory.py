"""Unit tests for InventoryManager accounting, P&L, exposure, and risk limits."""

from __future__ import annotations

from decimal import Decimal

import pytest

from marketmaker.market.models import OrderSide
from marketmaker.orderbook import ExecutionEngine, ExecutionRequest, OrderType
from marketmaker.risk import (
    DuplicateTradeError,
    InventoryConfig,
    InventoryManager,
    RiskLimitStatus,
)

pytestmark = pytest.mark.unit


def test_initial_inventory_state() -> None:
    """Manager initializes flat with configured initial cash and zero P&L."""
    mgr = InventoryManager(InventoryConfig(owner_id="mm_1", initial_cash=Decimal("1000.00")))
    snap = mgr.snapshot(Decimal("100.00"))

    assert snap.owner_id == "mm_1"
    assert snap.inventory == 0
    assert snap.cash == Decimal("1000.00")
    assert snap.average_entry_price == Decimal("0")
    assert snap.realized_pnl == Decimal("0")
    assert snap.unrealized_pnl == Decimal("0")
    assert snap.total_pnl == Decimal("0")
    assert snap.equity == Decimal("1000.00")
    assert snap.gross_exposure == Decimal("0")
    assert snap.trade_count == 0


def test_buy_sell_average_cost_partial_reduction_and_flip_through_zero() -> None:
    """Verify weighted-average cost, partial close, exact close, and long-to-short flip."""
    mgr = InventoryManager(InventoryConfig(initial_cash=Decimal("10000.00")))

    # 1. Buy 10 @ 100.00 -> inv=+10, avg=100.00, cash=9000
    mgr.process_fill("t1", OrderSide.BUY, Decimal("100.00"), 10, 1.0)
    # 2. Buy 10 @ 102.00 -> inv=+20, avg=101.00, cash=7980
    mgr.process_fill("t2", OrderSide.BUY, Decimal("102.00"), 10, 2.0)
    assert mgr.inventory == 20
    assert mgr.average_entry_price == Decimal("101.00")
    assert mgr.cash == Decimal("7980.00")
    assert mgr.realized_pnl == Decimal("0")

    # 3. Partial reduction: Sell 5 @ 105.00 -> inv=+15, avg stays 101.00, realized = (105-101)*5 = 20
    mgr.process_fill("t3", OrderSide.SELL, Decimal("105.00"), 5, 3.0)
    assert mgr.inventory == 15
    assert mgr.average_entry_price == Decimal("101.00")
    assert mgr.realized_pnl == Decimal("20.00")
    assert mgr.unrealized_pnl(Decimal("103.00")) == Decimal("30.00")
    assert mgr.total_pnl(Decimal("103.00")) == Decimal("50.00")

    # 4. Flip through zero: Sell 25 @ 103.00 -> closes 15 @ 103 (realized +30 -> total 50), opens -10 @ 103.00
    mgr.process_fill("t4", OrderSide.SELL, Decimal("103.00"), 25, 4.0)
    assert mgr.inventory == -10
    assert mgr.average_entry_price == Decimal("103.00")
    assert mgr.realized_pnl == Decimal("50.00")

    # Mark drops to 98.00 -> short unrealized = (98 - 103) * (-10) = +50.00
    snap = mgr.snapshot(Decimal("98.00"))
    assert snap.unrealized_pnl == Decimal("50.00")
    assert snap.total_pnl == Decimal("100.00")
    assert snap.signed_exposure == Decimal("-980.00")
    assert snap.gross_exposure == Decimal("980.00")

    # 5. Close short back to flat: Buy 10 @ 98.00 -> realized = 50 + 50 = 100, avg=0
    mgr.process_fill("t5", OrderSide.BUY, Decimal("98.00"), 10, 5.0)
    assert mgr.inventory == 0
    assert mgr.average_entry_price == Decimal("0")
    assert mgr.realized_pnl == Decimal("100.00")
    assert mgr.unrealized_pnl(Decimal("98.00")) == Decimal("0")


def test_duplicate_trade_protection_and_orderbook_ownership() -> None:
    """Trade deduplication prevents double-counting; OrderBook ownership is respected."""
    engine = ExecutionEngine()
    engine.execute_request(
        ExecutionRequest(
            order_id="mm-ask",
            owner_id="mm_agent",
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            quantity=10,
            price=Decimal("100.50"),
            timestamp=1.0,
        )
    )
    engine.execute_request(
        ExecutionRequest(
            order_id="other-ask",
            owner_id="other_maker",
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            quantity=10,
            price=Decimal("101.00"),
            timestamp=1.0,
        )
    )
    res = engine.execute_request(
        ExecutionRequest(
            order_id="flow-buy",
            owner_id="market_flow",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=15,
            timestamp=2.0,
        )
    )

    mgr = InventoryManager(InventoryConfig(owner_id="mm_agent"))
    # Only the trade involving mm_agent (10 @ 100.50) should be applied; other_maker trade ignored.
    applied = mgr.process_execution_result(res, engine.order_book)
    assert applied == 1
    assert mgr.inventory == -10
    assert mgr.cash == Decimal("1005.00")

    # Replaying the exact same ExecutionResult is idempotent (0 applied).
    assert mgr.process_execution_result(res, engine.order_book) == 0
    assert mgr.inventory == -10

    # Strict duplicate check raises DuplicateTradeError.
    with pytest.raises(DuplicateTradeError):
        mgr.process_trade(res.trades[0], engine.order_book, raise_on_duplicate=True)


def test_inventory_exposure_concentration_and_loss_limits() -> None:
    """Verify warning, inventory limit, exposure limit, and loss limit pre-trade gating."""
    cfg = InventoryConfig(
        owner_id="mm_agent",
        max_abs_inventory=20,
        inventory_warning_ratio=Decimal("0.70"),  # warning at 14
        max_gross_exposure=Decimal("2500.00"),
        exposure_warning_ratio=Decimal("0.80"),
        max_loss_limit=Decimal("100.00"),
        loss_warning_ratio=Decimal("0.70"),
    )
    mgr = InventoryManager(cfg)

    assert mgr.evaluate_limits(Decimal("100.00")).status == RiskLimitStatus.NORMAL

    # Fill 15 long @ 100.00 -> triggers INVENTORY_WARNING (15/20 = 0.75 >= 0.70).
    mgr.process_fill("t1", OrderSide.BUY, Decimal("100.00"), 15, 1.0)
    assert mgr.evaluate_limits(Decimal("100.00")).status == RiskLimitStatus.INVENTORY_WARNING

    # Pre-trade check blocks BUY 10 (would exceed 20) but allows BUY 5 and SELL 10.
    assert mgr.check_candidate_order(OrderSide.BUY, 10, Decimal("100.00")).allowed is False
    assert mgr.check_candidate_order(OrderSide.BUY, 5, Decimal("100.00")).allowed is True
    assert mgr.check_candidate_order(OrderSide.SELL, 10, Decimal("100.00")).allowed is True

    # Already-executed fill pushing to 22 is NEVER rejected retroactively.
    assert mgr.process_fill("t2", OrderSide.BUY, Decimal("100.00"), 7, 2.0) is True
    assert mgr.inventory == 22
    assert mgr.evaluate_limits(Decimal("100.00")).status == RiskLimitStatus.INVENTORY_LIMIT
    assert mgr.check_candidate_order(OrderSide.BUY, 1, Decimal("100.00")).allowed is False
    # Unwind SELL is still allowed.
    assert mgr.check_candidate_order(OrderSide.SELL, 5, Decimal("100.00")).allowed is True

    # Mark price drops to 95.00 -> unrealized = (95 - 100)*22 = -110 <= -100 -> LOSS_LIMIT.
    assert mgr.evaluate_limits(Decimal("95.00")).status == RiskLimitStatus.LOSS_LIMIT
    assert mgr.check_candidate_order(OrderSide.SELL, 5, Decimal("95.00")).allowed is False

