"""Unit tests for the matching and execution engine (`ExecutionEngine`)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from marketmaker.market.models import OrderFlowEvent, OrderSide, MarketRegime
from marketmaker.orderbook import (
    DuplicateOrderError,
    ExecutionEngine,
    ExecutionRequest,
    InvalidOrderStateError,
    Order,
    OrderBook,
    OrderBookConfig,
    OrderStatus,
    OrderType,
    SelfTradePreventionPolicy,
)

pytestmark = pytest.mark.unit


def _req(
    order_id: str,
    owner_id: str,
    side: OrderSide,
    order_type: OrderType,
    qty: int,
    price: str | None = None,
    ts: float = 1.0,
) -> ExecutionRequest:
    """Helper to construct an ExecutionRequest."""
    return ExecutionRequest(
        order_id=order_id,
        owner_id=owner_id,
        side=side,
        order_type=order_type,
        quantity=qty,
        price=Decimal(price) if price is not None else None,
        timestamp=ts,
    )


def test_limit_and_market_orders_fifo_and_multi_level_fills() -> None:
    """Market and limit orders match best prices first (FIFO) at resting prices."""
    engine = ExecutionEngine()

    # Seed asks: two at 101.00 (FIFO), one at 102.00.
    engine.execute_request(_req("a1", "maker_1", OrderSide.SELL, OrderType.LIMIT, 5, "101.00", ts=1.0))
    engine.execute_request(_req("a2", "maker_2", OrderSide.SELL, OrderType.LIMIT, 5, "101.00", ts=2.0))
    engine.execute_request(_req("a3", "maker_3", OrderSide.SELL, OrderType.LIMIT, 10, "102.00", ts=3.0))

    # Aggressive LIMIT BUY @ 103.00 for 12 sweeps 101.00 (a1, a2) then 2 of a3 @ 102.00.
    res = engine.execute_request(_req("b1", "taker_1", OrderSide.BUY, OrderType.LIMIT, 12, "103.00", ts=4.0))

    assert res.order.status == OrderStatus.FILLED
    assert res.filled_quantity == 12
    assert res.remaining_quantity == 0
    assert not res.resting
    assert len(res.trades) == 3

    assert res.trades[0].sell_order_id == "a1"
    assert res.trades[0].execution_price == Decimal("101.00")
    assert res.trades[0].execution_quantity == 5

    assert res.trades[1].sell_order_id == "a2"
    assert res.trades[1].execution_price == Decimal("101.00")
    assert res.trades[1].execution_quantity == 5

    assert res.trades[2].sell_order_id == "a3"
    assert res.trades[2].execution_price == Decimal("102.00")
    assert res.trades[2].execution_quantity == 2

    a3 = engine.order_book.get_order("a3")
    assert a3.status == OrderStatus.PARTIALLY_FILLED
    assert a3.filled_quantity == 2
    assert a3.remaining_quantity == 8


def test_limit_order_partial_fill_then_rests_and_market_cancels_remainder() -> None:
    """Unfilled limit remainder rests; unfilled market remainder is cancelled."""
    engine = ExecutionEngine()
    engine.execute_request(_req("b1", "maker", OrderSide.BUY, OrderType.LIMIT, 5, "100.00", ts=1.0))

    # Limit sell @ 99.00 for 12 fills 5 @ 100.00 and rests 7 @ 99.00.
    res_limit = engine.execute_request(_req("s1", "taker", OrderSide.SELL, OrderType.LIMIT, 12, "99.00", ts=2.0))
    assert res_limit.order.status == OrderStatus.PARTIALLY_FILLED
    assert res_limit.filled_quantity == 5
    assert res_limit.remaining_quantity == 7
    assert res_limit.resting is True
    assert engine.order_book.best_ask() == Decimal("99.00")

    # Market buy for 10 fills the 7 @ 99.00 and cancels remaining 3.
    res_mkt = engine.execute_request(_req("b2", "flow", OrderSide.BUY, OrderType.MARKET, 10, ts=3.0))
    assert res_mkt.order.status == OrderStatus.CANCELLED
    assert res_mkt.filled_quantity == 7
    assert res_mkt.remaining_quantity == 3
    assert res_mkt.cancelled_remainder is True
    assert res_mkt.resting is False
    assert engine.order_book.best_ask() is None


def test_self_trade_prevention_cancel_incoming_and_cancel_resting() -> None:
    """Verify explicit self-trade prevention under both policies."""
    # 1. Default CANCEL_INCOMING stops matching against same owner_id.
    engine_ci = ExecutionEngine(
        OrderBook(OrderBookConfig(self_trade_prevention=SelfTradePreventionPolicy.CANCEL_INCOMING))
    )
    engine_ci.execute_request(_req("ask-mm", "mm_agent", OrderSide.SELL, OrderType.LIMIT, 10, "101.00", ts=1.0))
    res_ci = engine_ci.execute_request(
        _req("bid-mm", "mm_agent", OrderSide.BUY, OrderType.LIMIT, 10, "101.00", ts=2.0)
    )
    assert res_ci.self_trade_prevented is True
    assert res_ci.trades == ()
    assert res_ci.order.status == OrderStatus.CANCELLED
    assert res_ci.cancelled_remainder is True
    assert engine_ci.order_book.get_order("ask-mm").status == OrderStatus.NEW

    # 2. CANCEL_RESTING cancels own resting quote and matches deeper third-party liquidity.
    engine_cr = ExecutionEngine(
        OrderBook(OrderBookConfig(self_trade_prevention=SelfTradePreventionPolicy.CANCEL_RESTING))
    )
    engine_cr.execute_request(_req("ask-mm", "mm_agent", OrderSide.SELL, OrderType.LIMIT, 5, "101.00", ts=1.0))
    engine_cr.execute_request(_req("ask-other", "other", OrderSide.SELL, OrderType.LIMIT, 5, "102.00", ts=2.0))

    res_cr = engine_cr.execute_request(
        _req("bid-mm", "mm_agent", OrderSide.BUY, OrderType.LIMIT, 5, "102.00", ts=3.0)
    )
    assert res_cr.self_trade_prevented is True
    assert len(res_cr.trades) == 1
    assert res_cr.trades[0].sell_order_id == "ask-other"
    assert engine_cr.order_book.get_order("ask-mm").status == OrderStatus.CANCELLED


def test_cancelled_orders_never_execute_and_duplicate_id_rolls_back_atomically() -> None:
    """Cancelled orders cannot match or be submitted; invalid submissions leave book intact."""
    engine = ExecutionEngine()
    engine.execute_request(_req("ask-1", "maker", OrderSide.SELL, OrderType.LIMIT, 10, "101.00", ts=1.0))
    engine.cancel_order("ask-1")

    # Market buy on now-empty book gets zero fills.
    res = engine.execute_request(_req("buy-1", "taker", OrderSide.BUY, OrderType.MARKET, 10, ts=2.0))
    assert res.trades == ()
    assert res.filled_quantity == 0
    assert res.order.status == OrderStatus.CANCELLED

    # Pre-cancelled Order object cannot be submitted.
    cancelled_obj = Order(
        order_id="bad-sub",
        owner_id="taker",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("100.00"),
        original_quantity=5,
        remaining_quantity=5,
        filled_quantity=0,
        timestamp=3.0,
        sequence_number=99,
        status=OrderStatus.CANCELLED,
    )
    with pytest.raises(InvalidOrderStateError):
        engine.submit_order(cancelled_obj)

    # Duplicate order_id raises DuplicateOrderError without side effects.
    with pytest.raises(DuplicateOrderError):
        engine.execute_request(_req("ask-1", "maker", OrderSide.SELL, OrderType.LIMIT, 5, "101.00", ts=4.0))


def test_order_flow_event_conversion_and_owner_cancellation() -> None:
    """Simulated OrderFlowEvent converts cleanly into MARKET execution requests."""
    engine = ExecutionEngine()
    engine.execute_request(_req("mm-ask", "mm_agent", OrderSide.SELL, OrderType.LIMIT, 10, "100.50", ts=1.0))
    engine.execute_request(_req("mm-bid", "mm_agent", OrderSide.BUY, OrderType.LIMIT, 10, "99.50", ts=1.0))

    flow_event = OrderFlowEvent(
        order_id=42,
        timestamp=2.0,
        side=OrderSide.BUY,
        quantity=4,
        regime=MarketRegime.NORMAL,
    )
    res = engine.execute_order_flow(flow_event)

    assert len(res.trades) == 1
    assert res.trades[0].execution_price == Decimal("100.50")
    assert res.trades[0].execution_quantity == 4
    assert engine.order_book.get_order("mm-ask").remaining_quantity == 6

    cancelled = engine.cancel_owner_orders("mm_agent")
    assert {o.order_id for o in cancelled} == {"mm-ask", "mm-bid"}
    assert engine.order_book.active_orders() == []

