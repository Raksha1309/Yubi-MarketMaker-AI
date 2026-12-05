"""Invariant and stress tests for OrderBook and ExecutionEngine."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import numpy as np
import pytest

from marketmaker.market import MarketSimulationConfig, MarketSimulator, OrderSide
from marketmaker.orderbook import (
    DuplicateOrderError,
    ExecutionEngine,
    ExecutionRequest,
    OrderBook,
    OrderBookConfig,
    OrderStatus,
    OrderType,
)

pytestmark = pytest.mark.invariant


def _assert_all_invariants(engine: ExecutionEngine, cancelled_filled_snapshot: dict[str, int]) -> None:
    """Assert core order book, accounting, priority, and risk-free invariants."""
    book = engine.order_book
    tick = book.config.tick_size
    all_orders = book.all_orders()
    orders_by_id = {order.order_id: order for order in all_orders}

    # 1. Non-crossed book invariant when both sides exist.
    best_bid = book.best_bid()
    best_ask = book.best_ask()
    if best_bid is not None and best_ask is not None:
        assert best_bid < best_ask
        spread = book.spread()
        assert spread is not None and spread > Decimal("0")

    # 2. Price-time priority on active bid and ask lists.
    active_bids = book.active_orders(OrderSide.BUY)
    for prev, curr in zip(active_bids, active_bids[1:]):
        assert prev.price is not None and curr.price is not None
        assert prev.price >= curr.price
        if prev.price == curr.price:
            assert prev.sequence_number < curr.sequence_number

    active_asks = book.active_orders(OrderSide.SELL)
    for prev, curr in zip(active_asks, active_asks[1:]):
        assert prev.price is not None and curr.price is not None
        assert prev.price <= curr.price
        if prev.price == curr.price:
            assert prev.sequence_number < curr.sequence_number

    # 3. Active vs terminal state consistency and quantity conservation.
    active_ids = {order.order_id for order in book.active_orders()}
    for order in all_orders:
        assert order.remaining_quantity >= 0
        assert order.filled_quantity >= 0
        assert order.filled_quantity <= order.original_quantity
        assert order.filled_quantity + order.remaining_quantity == order.original_quantity

        if order.status in {OrderStatus.FILLED, OrderStatus.CANCELLED}:
            assert order.order_id not in active_ids
        else:
            assert order.order_id in active_ids
            assert order.remaining_quantity > 0

        if order.status == OrderStatus.FILLED:
            assert order.remaining_quantity == 0
        if order.status == OrderStatus.CANCELLED:
            prev_filled = cancelled_filled_snapshot.setdefault(order.order_id, order.filled_quantity)
            assert order.filled_quantity == prev_filled

    # 4. Trade invariants: unique IDs, valid refs, positive qty/price, no self-trade, exact fill sums.
    seen_trade_ids: set[str] = set()
    traded_qty_by_order: dict[str, int] = defaultdict(int)

    for trade in engine.trades:
        assert trade.trade_id not in seen_trade_ids
        seen_trade_ids.add(trade.trade_id)

        assert trade.execution_quantity > 0
        assert trade.execution_price > Decimal("0")
        assert trade.execution_price % tick == Decimal("0")
        assert trade.buy_order_id != trade.sell_order_id

        buy_order = orders_by_id[trade.buy_order_id]
        sell_order = orders_by_id[trade.sell_order_id]
        assert buy_order.side == OrderSide.BUY
        assert sell_order.side == OrderSide.SELL
        assert buy_order.owner_id != sell_order.owner_id

        if buy_order.order_type == OrderType.LIMIT:
            assert buy_order.price is not None
            assert trade.execution_price <= buy_order.price
        if sell_order.order_type == OrderType.LIMIT:
            assert sell_order.price is not None
            assert trade.execution_price >= sell_order.price

        traded_qty_by_order[trade.buy_order_id] += trade.execution_quantity
        traded_qty_by_order[trade.sell_order_id] += trade.execution_quantity

    for order in all_orders:
        assert traded_qty_by_order[order.order_id] == order.filled_quantity


def test_orderbook_and_execution_invariants_under_seeded_stochastic_stress() -> None:
    """Verify all LOB & execution invariants across 300 steps of mixed order flow."""
    tick = Decimal("0.01")
    engine = ExecutionEngine(OrderBook(OrderBookConfig(tick_size=tick)))
    sim = MarketSimulator(MarketSimulationConfig(seed=42, initial_price=100.0))
    rng = np.random.default_rng(seed=2026)

    owners = ("mm_agent", "trader_a", "trader_b")
    cancelled_filled_snapshot: dict[str, int] = {}
    req_counter = 0

    events = sim.run(num_steps=300)
    for event in events:
        mid_dec = Decimal(f"{event.mid_price:.2f}")

        # Submit several random limit quotes/orders around current simulated mid.
        for _ in range(3):
            req_counter += 1
            owner = str(rng.choice(owners))
            side = OrderSide.BUY if bool(rng.random() < 0.5) else OrderSide.SELL
            offset_ticks = int(rng.integers(-4, 8))
            if side == OrderSide.BUY:
                price = max(tick, mid_dec - (Decimal(offset_ticks) * tick))
            else:
                price = max(tick, mid_dec + (Decimal(offset_ticks) * tick))

            qty = int(rng.integers(1, 25))
            engine.execute_request(
                ExecutionRequest(
                    order_id=f"sim-req-{req_counter}",
                    owner_id=owner,
                    side=side,
                    order_type=OrderType.LIMIT,
                    quantity=qty,
                    price=price,
                    timestamp=event.timestamp,
                )
            )
            _assert_all_invariants(engine, cancelled_filled_snapshot)

        # Convert all Stage 1 OrderFlowEvents into MARKET execution requests.
        for flow_order in event.orders:
            engine.execute_order_flow(flow_order, owner_id="market_flow")
            _assert_all_invariants(engine, cancelled_filled_snapshot)

        # Periodically cancel a random active resting order.
        active = engine.order_book.active_orders()
        if active and bool(rng.random() < 0.35):
            victim = active[int(rng.integers(0, len(active)))]
            engine.cancel_order(victim.order_id)
            _assert_all_invariants(engine, cancelled_filled_snapshot)

    # Verify atomic rollback on error does not corrupt state or duplicate trades.
    pre_depth = engine.order_book.get_depth()
    pre_trade_count = len(engine.trades)
    with pytest.raises(DuplicateOrderError):
        engine.execute_request(
            ExecutionRequest(
                order_id="sim-req-1",
                owner_id="trader_a",
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=5,
                timestamp=999.0,
            )
        )
    assert engine.order_book.get_depth() == pre_depth
    assert len(engine.trades) == pre_trade_count
    assert len(engine.trades) > 0

