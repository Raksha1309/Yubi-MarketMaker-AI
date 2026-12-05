"""Unit tests for the Limit Order Book (`OrderBook`)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from marketmaker.market.models import OrderSide
from marketmaker.orderbook import (
    DuplicateOrderError,
    InvalidOrderError,
    InvalidOrderStateError,
    InvalidTickSizeError,
    Order,
    OrderBook,
    OrderBookConfig,
    OrderNotFoundError,
    OrderStatus,
    OrderType,
)

pytestmark = pytest.mark.unit


def _limit_order(
    order_id: str,
    side: OrderSide,
    price: str,
    qty: int,
    seq: int = 1,
    owner_id: str = "trader_1",
    timestamp: float = 1.0,
) -> Order:
    """Construct a valid NEW limit order for tests."""
    return Order(
        order_id=order_id,
        owner_id=owner_id,
        side=side,
        order_type=OrderType.LIMIT,
        price=Decimal(price),
        original_quantity=qty,
        remaining_quantity=qty,
        filled_quantity=0,
        timestamp=timestamp,
        sequence_number=seq,
        status=OrderStatus.NEW,
    )


def test_empty_book_properties() -> None:
    """An empty book has None best prices, spread, mid-price, and empty depth."""
    book = OrderBook()

    assert book.best_bid() is None
    assert book.best_ask() is None
    assert book.best_bid_order() is None
    assert book.best_ask_order() is None
    assert book.spread() is None
    assert book.mid_price() is None
    assert book.active_orders() == []

    depth = book.get_depth()
    assert depth.bids == ()
    assert depth.asks == ()
    assert depth.spread is None
    assert depth.mid_price is None


def test_best_prices_spread_mid_and_depth() -> None:
    """Book tracks best bid/ask, spread, mid-price, and aggregated depth levels."""
    book = OrderBook()
    book.add_limit_order(_limit_order("b1", OrderSide.BUY, "99.50", 10, seq=1))
    book.add_limit_order(_limit_order("b2", OrderSide.BUY, "99.00", 20, seq=2))
    book.add_limit_order(_limit_order("b3", OrderSide.BUY, "99.50", 5, seq=3))
    book.add_limit_order(_limit_order("a1", OrderSide.SELL, "100.50", 12, seq=4))
    book.add_limit_order(_limit_order("a2", OrderSide.SELL, "101.00", 8, seq=5))

    assert book.best_bid() == Decimal("99.50")
    assert book.best_ask() == Decimal("100.50")
    assert book.spread() == Decimal("1.00")
    assert book.mid_price() == Decimal("100.00")

    depth = book.get_depth(levels=1)
    assert len(depth.bids) == 1
    assert depth.bids[0].price == Decimal("99.50")
    assert depth.bids[0].total_quantity == 15
    assert depth.bids[0].order_count == 2

    assert len(depth.asks) == 1
    assert depth.asks[0].price == Decimal("100.50")
    assert depth.asks[0].total_quantity == 12
    assert depth.asks[0].order_count == 1


def test_price_time_priority_ordering() -> None:
    """Active orders respect highest bid / lowest ask first, then FIFO within price."""
    book = OrderBook()
    book.add_limit_order(_limit_order("b_low", OrderSide.BUY, "98.00", 10, seq=1))
    book.add_limit_order(_limit_order("b_hi_1", OrderSide.BUY, "99.00", 10, seq=2))
    book.add_limit_order(_limit_order("b_hi_2", OrderSide.BUY, "99.00", 10, seq=3))

    book.add_limit_order(_limit_order("a_hi", OrderSide.SELL, "102.00", 10, seq=4))
    book.add_limit_order(_limit_order("a_lo_1", OrderSide.SELL, "101.00", 10, seq=5))
    book.add_limit_order(_limit_order("a_lo_2", OrderSide.SELL, "101.00", 10, seq=6))

    bid_ids = [o.order_id for o in book.active_orders(OrderSide.BUY)]
    ask_ids = [o.order_id for o in book.active_orders(OrderSide.SELL)]
    assert bid_ids == ["b_hi_1", "b_hi_2", "b_low"]
    assert ask_ids == ["a_lo_1", "a_lo_2", "a_hi"]
    assert book.best_bid_order() is not None and book.best_bid_order().order_id == "b_hi_1"
    assert book.best_ask_order() is not None and book.best_ask_order().order_id == "a_lo_1"


def test_cancellation_and_filled_removal() -> None:
    """Cancelling and filling remove orders from active book and prune empty levels."""
    book = OrderBook()
    book.add_limit_order(_limit_order("b1", OrderSide.BUY, "99.00", 10, seq=1))
    book.add_limit_order(_limit_order("b2", OrderSide.BUY, "98.00", 10, seq=2))

    cancelled = book.cancel_order("b1")
    assert cancelled.status == OrderStatus.CANCELLED
    assert cancelled.remaining_quantity == 10
    assert book.best_bid() == Decimal("98.00")
    assert [o.order_id for o in book.active_orders()] == ["b2"]

    with pytest.raises(InvalidOrderStateError):
        book.cancel_order("b1")

    with pytest.raises(OrderNotFoundError):
        book.cancel_order("unknown-id")

    partial = book.apply_resting_fill("b2", 4)
    assert partial.status == OrderStatus.PARTIALLY_FILLED
    assert partial.filled_quantity == 4
    assert partial.remaining_quantity == 6

    filled = book.apply_resting_fill("b2", 6)
    assert filled.status == OrderStatus.FILLED
    assert filled.remaining_quantity == 0
    assert book.best_bid() is None
    assert book.active_orders() == []


def test_duplicate_ids_and_invalid_values_rejected() -> None:
    """Book and Order models reject duplicate IDs, bad tick sizes, and invalid values."""
    book = OrderBook(OrderBookConfig(tick_size=Decimal("0.05")))
    book.add_limit_order(_limit_order("ord-1", OrderSide.BUY, "100.00", 10, seq=1))

    with pytest.raises(DuplicateOrderError):
        book.add_limit_order(_limit_order("ord-1", OrderSide.BUY, "100.00", 5, seq=2))

    with pytest.raises(InvalidTickSizeError):
        book.add_limit_order(_limit_order("ord-bad-tick", OrderSide.BUY, "100.02", 5, seq=3))

    book.add_limit_order(_limit_order("ask-1", OrderSide.SELL, "101.00", 10, seq=4))
    with pytest.raises(InvalidOrderError):
        book.add_limit_order(_limit_order("cross-bid", OrderSide.BUY, "101.00", 5, seq=5))

    with pytest.raises(ValidationError):
        Order(
            order_id="bad-price",
            owner_id="owner",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            price=Decimal("-1.00"),
            original_quantity=10,
            remaining_quantity=10,
            filled_quantity=0,
            timestamp=1.0,
            sequence_number=1,
        )

    with pytest.raises(ValidationError):
        Order(
            order_id="bad-qty",
            owner_id="owner",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            price=Decimal("100.00"),
            original_quantity=0,
            remaining_quantity=0,
            filled_quantity=0,
            timestamp=1.0,
            sequence_number=1,
        )

    with pytest.raises(ValidationError):
        Order(
            order_id="bad-conservation",
            owner_id="owner",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            price=Decimal("100.00"),
            original_quantity=10,
            remaining_quantity=4,
            filled_quantity=5,
            timestamp=1.0,
            sequence_number=1,
            status=OrderStatus.PARTIALLY_FILLED,
        )

