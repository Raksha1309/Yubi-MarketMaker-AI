"""Invariant tests for InventoryManager accounting and exposure consistency."""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pytest

from marketmaker.market import MarketSimulationConfig, MarketSimulator, OrderSide
from marketmaker.orderbook import ExecutionEngine, ExecutionRequest, OrderBook, OrderBookConfig, OrderType
from marketmaker.risk import InventoryConfig, InventoryManager

pytestmark = pytest.mark.invariant


def test_inventory_accounting_conservation_and_deduplication_invariants() -> None:
    """Verify cash, P&L, exposure, and exactly-once accounting across 250 stochastic trades."""
    rng = np.random.default_rng(seed=101)
    tick = Decimal("0.01")
    engine = ExecutionEngine(OrderBook(OrderBookConfig(tick_size=tick)))
    initial_cash = Decimal("50000.00")
    mgr = InventoryManager(
        InventoryConfig(
            owner_id="mm_agent",
            initial_cash=initial_cash,
            max_abs_inventory=10_000,
            max_gross_exposure=Decimal("10000000"),
            max_loss_limit=Decimal("1000000"),
        )
    )
    sim = MarketSimulator(MarketSimulationConfig(seed=42, initial_price=100.0))

    expected_cash = initial_cash
    expected_inventory = 0
    expected_buy_vol = 0
    expected_sell_vol = 0
    req_id = 0

    for event in sim.run(num_steps=250):
        mid = Decimal(f"{event.mid_price:.2f}")

        # Place resting mm_agent quotes around mid.
        req_id += 1
        engine.execute_request(
            ExecutionRequest(
                order_id=f"mm-b-{req_id}",
                owner_id="mm_agent",
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT,
                quantity=int(rng.integers(1, 20)),
                price=max(tick, mid - Decimal("0.05")),
                timestamp=event.timestamp,
            )
        )
        req_id += 1
        engine.execute_request(
            ExecutionRequest(
                order_id=f"mm-s-{req_id}",
                owner_id="mm_agent",
                side=OrderSide.SELL,
                order_type=OrderType.LIMIT,
                quantity=int(rng.integers(1, 20)),
                price=mid + Decimal("0.05"),
                timestamp=event.timestamp,
            )
        )

        # Aggressive counterparties cross mm_agent quotes.
        for _ in range(2):
            req_id += 1
            side = OrderSide.BUY if bool(rng.random() < 0.5) else OrderSide.SELL
            res = engine.execute_request(
                ExecutionRequest(
                    order_id=f"taker-{req_id}",
                    owner_id="counterparty",
                    side=side,
                    order_type=OrderType.MARKET,
                    quantity=int(rng.integers(1, 25)),
                    timestamp=event.timestamp,
                )
            )
            for trade in res.trades:
                buy_order = engine.order_book.get_order(trade.buy_order_id)
                sell_order = engine.order_book.get_order(trade.sell_order_id)
                if buy_order.owner_id == "mm_agent":
                    expected_cash -= trade.execution_price * Decimal(trade.execution_quantity)
                    expected_inventory += trade.execution_quantity
                    expected_buy_vol += trade.execution_quantity
                elif sell_order.owner_id == "mm_agent":
                    expected_cash += trade.execution_price * Decimal(trade.execution_quantity)
                    expected_inventory -= trade.execution_quantity
                    expected_sell_vol += trade.execution_quantity

                assert mgr.process_trade(trade, engine.order_book) is True
                # Replay same trade: must NOT double-count!
                assert mgr.process_trade(trade, engine.order_book) is False

        engine.cancel_owner_orders("mm_agent")

        snap = mgr.snapshot(mid)
        assert snap.cash == expected_cash
        assert snap.inventory == expected_inventory
        assert snap.buy_volume == expected_buy_vol
        assert snap.sell_volume == expected_sell_vol

        # Fundamental accounting conservation identity:
        # Equity = Cash + Inventory * Mark == InitialCash + RealizedPnL + UnrealizedPnL
        assert abs(snap.total_pnl - (snap.realized_pnl + snap.unrealized_pnl)) < Decimal("1e-12")
        assert abs(snap.equity - (initial_cash + snap.total_pnl)) < Decimal("1e-12")
        assert snap.gross_exposure == Decimal(abs(snap.inventory)) * mid
        assert abs(snap.signed_exposure) == snap.gross_exposure
        if snap.inventory == 0:
            assert snap.average_entry_price == Decimal("0")
            assert snap.unrealized_pnl == Decimal("0")

    assert mgr.trade_count > 0

