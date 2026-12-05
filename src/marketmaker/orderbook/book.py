"""Deterministic in-memory Limit Order Book with strict price-time priority."""

from __future__ import annotations

import bisect
from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from marketmaker.logging_config import get_logger
from marketmaker.market.models import OrderSide
from marketmaker.orderbook.models import (
    DuplicateOrderError,
    InvalidOrderError,
    InvalidOrderStateError,
    InvalidTickSizeError,
    Order,
    OrderBookConfig,
    OrderBookDepth,
    OrderNotFoundError,
    OrderStatus,
    OrderType,
    PriceLevelSnapshot,
)

logger = get_logger("orderbook.book")


@dataclass(frozen=True)
class _BookSnapshot:
    """Internal immutable-copy snapshot used for atomic matching rollback."""

    bids: dict[Decimal, deque[Order]]
    asks: dict[Decimal, deque[Order]]
    bid_prices: list[Decimal]
    ask_prices: list[Decimal]
    orders: dict[str, Order]
    active_ids: set[str]


class OrderBook:
    """In-memory Limit Order Book enforcing price-time priority and tick constraints.

    Bids are ordered from highest price to lowest price; asks are ordered from
    lowest price to highest price. Within any price level, orders are stored in
    strict FIFO (earliest arrival first) order.
    """

    def __init__(self, config: OrderBookConfig | None = None) -> None:
        """Initialize an empty Limit Order Book.

        Args:
            config: Optional ``OrderBookConfig`` defining tick size and STP policy.
        """
        self._config = config or OrderBookConfig()
        self._bids: dict[Decimal, deque[Order]] = {}
        self._asks: dict[Decimal, deque[Order]] = {}
        self._bid_prices: list[Decimal] = []  # Sorted ascending; best bid is [-1].
        self._ask_prices: list[Decimal] = []  # Sorted ascending; best ask is [0].
        self._orders: dict[str, Order] = {}
        self._active_ids: set[str] = set()

    @property
    def config(self) -> OrderBookConfig:
        """Return the immutable order book configuration."""
        return self._config

    def validate_price_tick(self, price: Decimal) -> None:
        """Verify that ``price`` is finite, positive, and aligned to ``tick_size``."""
        if not price.is_finite() or price <= Decimal("0"):
            raise InvalidOrderError(f"Price must be finite and positive, got {price}.")
        if self._config.enforce_tick_size:
            remainder = price % self._config.tick_size
            if remainder != Decimal("0"):
                raise InvalidTickSizeError(
                    f"Price {price} is not a multiple of tick_size {self._config.tick_size}."
                )

    def has_order(self, order_id: str) -> bool:
        """Return True if ``order_id`` has ever been registered in this book."""
        return order_id in self._orders

    def get_order(self, order_id: str) -> Order:
        """Return the current ``Order`` record for ``order_id`` or raise ``OrderNotFoundError``."""
        try:
            return self._orders[order_id]
        except KeyError as exc:
            raise OrderNotFoundError(f"Order not found: {order_id}") from exc

    def _side_structures(
        self, side: OrderSide
    ) -> tuple[dict[Decimal, deque[Order]], list[Decimal]]:
        """Return the price-level map and sorted price list for ``side``."""
        if side == OrderSide.BUY:
            return self._bids, self._bid_prices
        return self._asks, self._ask_prices

    def _remove_price_level(self, price_list: list[Decimal], price: Decimal) -> None:
        """Remove an empty price level from a sorted ascending price list."""
        idx = bisect.bisect_left(price_list, price)
        if idx < len(price_list) and price_list[idx] == price:
            price_list.pop(idx)

    def add_limit_order(self, order: Order) -> Order:
        """Rest a non-crossing active LIMIT order in the order book.

        Args:
            order: Active ``Order`` with ``order_type == OrderType.LIMIT``.

        Returns:
            The stored ``Order`` instance.

        Raises:
            DuplicateOrderError: If ``order.order_id`` already exists in the book.
            InvalidOrderError: If not a LIMIT order, invalid price, or crosses the spread.
            InvalidOrderStateError: If order is already FILLED or CANCELLED.
            InvalidTickSizeError: If price does not align with ``tick_size``.
        """
        if order.order_id in self._orders:
            raise DuplicateOrderError(f"Duplicate order_id: {order.order_id}")
        if order.order_type != OrderType.LIMIT or order.price is None:
            raise InvalidOrderError("Only LIMIT orders with a valid price can rest on the order book.")
        if not order.is_active:
            raise InvalidOrderStateError(
                f"Cannot add non-active order {order.order_id} with status {order.status.value}."
            )

        self.validate_price_tick(order.price)

        # Prevent resting a crossed book when orders are added directly.
        if order.side == OrderSide.BUY:
            ask = self.best_ask()
            if ask is not None and order.price >= ask:
                raise InvalidOrderError(
                    f"Crossing BUY limit {order.price} >= best_ask {ask}; submit via ExecutionEngine."
                )
        else:
            bid = self.best_bid()
            if bid is not None and order.price <= bid:
                raise InvalidOrderError(
                    f"Crossing SELL limit {order.price} <= best_bid {bid}; submit via ExecutionEngine."
                )

        levels, price_list = self._side_structures(order.side)
        if order.price not in levels:
            levels[order.price] = deque()
            bisect.insort(price_list, order.price)

        levels[order.price].append(order)
        self._orders[order.order_id] = order
        self._active_ids.add(order.order_id)
        logger.debug(
            "Added resting order %s (%s %d @ %s)",
            order.order_id,
            order.side.value,
            order.remaining_quantity,
            order.price,
        )
        return order

    def cancel_order(self, order_id: str) -> Order:
        """Cancel an active resting order and remove it from the book.

        Args:
            order_id: Identifier of the active resting order to cancel.

        Returns:
            Updated ``Order`` with status ``OrderStatus.CANCELLED``.

        Raises:
            OrderNotFoundError: If ``order_id`` does not exist.
            InvalidOrderStateError: If the order is already FILLED or CANCELLED.
        """
        existing = self.get_order(order_id)
        if not existing.is_active or existing.order_id not in self._active_ids:
            raise InvalidOrderStateError(
                f"Cannot cancel order {order_id} with status {existing.status.value}."
            )

        assert existing.price is not None
        levels, price_list = self._side_structures(existing.side)
        queue = levels.get(existing.price)
        if queue is None:
            raise InvalidOrderStateError(f"Price level {existing.price} missing for active order {order_id}.")

        removed = False
        new_queue: deque[Order] = deque()
        for item in queue:
            if item.order_id == order_id:
                removed = True
            else:
                new_queue.append(item)

        if not removed:
            raise InvalidOrderStateError(f"Active order {order_id} missing from level queue.")

        if new_queue:
            levels[existing.price] = new_queue
        else:
            del levels[existing.price]
            self._remove_price_level(price_list, existing.price)

        cancelled_order = existing.model_copy(update={"status": OrderStatus.CANCELLED})
        Order.model_validate(cancelled_order.model_dump())

        self._orders[order_id] = cancelled_order
        self._active_ids.remove(order_id)
        logger.debug("Cancelled order %s (remaining=%d)", order_id, cancelled_order.remaining_quantity)
        return cancelled_order

    def best_bid(self) -> Decimal | None:
        """Return the highest active bid price, or None if the bid side is empty."""
        return self._bid_prices[-1] if self._bid_prices else None

    def best_ask(self) -> Decimal | None:
        """Return the lowest active ask price, or None if the ask side is empty."""
        return self._ask_prices[0] if self._ask_prices else None

    def best_bid_order(self) -> Order | None:
        """Return the earliest resting order at the highest bid price, or None."""
        price = self.best_bid()
        if price is None:
            return None
        return self._bids[price][0]

    def best_ask_order(self) -> Order | None:
        """Return the earliest resting order at the lowest ask price, or None."""
        price = self.best_ask()
        if price is None:
            return None
        return self._asks[price][0]

    def spread(self) -> Decimal | None:
        """Return ``best_ask - best_bid`` when both sides exist, else None."""
        bid = self.best_bid()
        ask = self.best_ask()
        if bid is None or ask is None:
            return None
        return ask - bid

    def mid_price(self) -> Decimal | None:
        """Return ``(best_bid + best_ask) / 2`` when both sides exist, else None."""
        bid = self.best_bid()
        ask = self.best_ask()
        if bid is None or ask is None:
            return None
        return (bid + ask) / Decimal("2")

    def active_orders(self, side: OrderSide | None = None) -> list[Order]:
        """Return all active orders in strict price-time priority order.

        Args:
            side: Optional side filter (BUY or SELL). When None, returns bids
                (highest-to-lowest) followed by asks (lowest-to-highest).
        """
        result: list[Order] = []
        if side is None or side == OrderSide.BUY:
            for price in reversed(self._bid_prices):
                result.extend(self._bids[price])
        if side is None or side == OrderSide.SELL:
            for price in self._ask_prices:
                result.extend(self._asks[price])
        return result

    def all_orders(self) -> list[Order]:
        """Return all orders ever registered in the book (active, filled, and cancelled)."""
        return list(self._orders.values())

    def get_depth(self, levels: int | None = None) -> OrderBookDepth:
        """Return aggregated bid and ask market depth up to ``levels`` per side."""
        if levels is not None and levels <= 0:
            raise ValueError(f"levels must be positive when provided, got {levels}.")

        bid_prices = list(reversed(self._bid_prices))
        ask_prices = list(self._ask_prices)
        if levels is not None:
            bid_prices = bid_prices[:levels]
            ask_prices = ask_prices[:levels]

        bids = tuple(
            PriceLevelSnapshot(
                price=price,
                total_quantity=sum(order.remaining_quantity for order in self._bids[price]),
                order_count=len(self._bids[price]),
            )
            for price in bid_prices
        )
        asks = tuple(
            PriceLevelSnapshot(
                price=price,
                total_quantity=sum(order.remaining_quantity for order in self._asks[price]),
                order_count=len(self._asks[price]),
            )
            for price in ask_prices
        )
        return OrderBookDepth(
            bids=bids,
            asks=asks,
            best_bid=self.best_bid(),
            best_ask=self.best_ask(),
            spread=self.spread(),
            mid_price=self.mid_price(),
        )

    def apply_resting_fill(self, order_id: str, fill_quantity: int) -> Order:
        """Apply a fill against the priority head resting order at its price level.

        Removes the order and empty price level automatically when fully filled.
        """
        if fill_quantity <= 0:
            raise InvalidOrderError(f"fill_quantity must be positive, got {fill_quantity}.")

        existing = self.get_order(order_id)
        if not existing.is_active or order_id not in self._active_ids:
            raise InvalidOrderStateError(f"Cannot fill non-active order {order_id}.")
        if fill_quantity > existing.remaining_quantity:
            raise InvalidOrderError(
                f"Overfill attempted on {order_id}: fill={fill_quantity} > remaining={existing.remaining_quantity}."
            )

        assert existing.price is not None
        levels, price_list = self._side_structures(existing.side)
        queue = levels[existing.price]
        if not queue or queue[0].order_id != order_id:
            raise InvalidOrderStateError(
                f"Order {order_id} is not at FIFO head of price level {existing.price}."
            )

        new_filled = existing.filled_quantity + fill_quantity
        new_remaining = existing.remaining_quantity - fill_quantity
        new_status = OrderStatus.FILLED if new_remaining == 0 else OrderStatus.PARTIALLY_FILLED

        updated = existing.model_copy(
            update={
                "filled_quantity": new_filled,
                "remaining_quantity": new_remaining,
                "status": new_status,
            }
        )
        Order.model_validate(updated.model_dump())

        if new_remaining == 0:
            queue.popleft()
            if not queue:
                del levels[existing.price]
                self._remove_price_level(price_list, existing.price)
            self._active_ids.remove(order_id)
        else:
            queue[0] = updated

        self._orders[order_id] = updated
        return updated

    def record_terminal_order(self, order: Order) -> None:
        """Register a non-resting terminal order (FILLED or CANCELLED) in history."""
        if order.order_id in self._orders:
            raise DuplicateOrderError(f"Duplicate order_id: {order.order_id}")
        if order.is_active:
            raise InvalidOrderStateError(
                f"Active order {order.order_id} must rest via add_limit_order()."
            )
        self._orders[order.order_id] = order

    def create_snapshot(self) -> _BookSnapshot:
        """Capture a lightweight rollback snapshot of book containers."""
        return _BookSnapshot(
            bids={price: deque(q) for price, q in self._bids.items()},
            asks={price: deque(q) for price, q in self._asks.items()},
            bid_prices=list(self._bid_prices),
            ask_prices=list(self._ask_prices),
            orders=dict(self._orders),
            active_ids=set(self._active_ids),
        )

    def restore_snapshot(self, snapshot: _BookSnapshot) -> None:
        """Restore the book to a previously captured snapshot on matching error."""
        self._bids = {price: deque(q) for price, q in snapshot.bids.items()}
        self._asks = {price: deque(q) for price, q in snapshot.asks.items()}
        self._bid_prices = list(snapshot.bid_prices)
        self._ask_prices = list(snapshot.ask_prices)
        self._orders = dict(snapshot.orders)
        self._active_ids = set(snapshot.active_ids)

