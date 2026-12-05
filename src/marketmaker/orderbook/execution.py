"""Atomic price-time matching and order execution engine."""

from __future__ import annotations

from decimal import Decimal

from marketmaker.logging_config import get_logger
from marketmaker.market.models import OrderFlowEvent, OrderSide
from marketmaker.orderbook.book import OrderBook
from marketmaker.orderbook.models import (
    DuplicateOrderError,
    ExecutionRequest,
    ExecutionResult,
    InvalidOrderStateError,
    Order,
    OrderStatus,
    OrderType,
    SelfTradePreventionPolicy,
    Trade,
)

logger = get_logger("orderbook.execution")


class ExecutionEngine:
    """Executes MARKET and LIMIT orders atomically against an ``OrderBook``.

    Enforces price-time priority, resting-price execution, partial fills,
    self-trade prevention, and strict accounting/state invariants.
    """

    def __init__(self, order_book: OrderBook | None = None) -> None:
        """Initialize the execution engine bound to an ``OrderBook``.

        Args:
            order_book: Optional existing ``OrderBook`` instance. A default
                ``OrderBook`` is created when omitted.
        """
        self._book = order_book if order_book is not None else OrderBook()
        self._sequence_counter = 0
        self._trade_counter = 0
        self._trades: list[Trade] = []

    @property
    def order_book(self) -> OrderBook:
        """Return the underlying ``OrderBook`` instance."""
        return self._book

    @property
    def trades(self) -> tuple[Trade, ...]:
        """Return an immutable snapshot of all executed trades."""
        return tuple(self._trades)

    def _next_sequence_number(self) -> int:
        """Return the next monotonic order sequence number."""
        self._sequence_counter += 1
        return self._sequence_counter

    def _next_trade_id(self) -> str:
        """Return the next unique trade identifier."""
        self._trade_counter += 1
        return f"trd-{self._trade_counter}"

    def execute_request(self, request: ExecutionRequest) -> ExecutionResult:
        """Convert a clean ``ExecutionRequest`` into a validated ``Order`` and execute it."""
        if self._book.has_order(request.order_id):
            raise DuplicateOrderError(f"Duplicate order_id: {request.order_id}")
        if request.order_type == OrderType.LIMIT and request.price is not None:
            self._book.validate_price_tick(request.price)

        order = Order(
            order_id=request.order_id,
            owner_id=request.owner_id,
            side=request.side,
            order_type=request.order_type,
            price=request.price,
            original_quantity=request.quantity,
            remaining_quantity=request.quantity,
            filled_quantity=0,
            timestamp=request.timestamp,
            sequence_number=self._next_sequence_number(),
            status=OrderStatus.NEW,
        )
        return self.submit_order(order)

    def execute_order_flow(
        self,
        event: OrderFlowEvent,
        owner_id: str = "market_flow",
        order_id_prefix: str = "flow",
    ) -> ExecutionResult:
        """Convert a simulated ``OrderFlowEvent`` into a MARKET execution request and run it."""
        request = ExecutionRequest(
            order_id=f"{order_id_prefix}-{event.order_id}",
            owner_id=owner_id,
            side=event.side,
            order_type=OrderType.MARKET,
            quantity=event.quantity,
            timestamp=event.timestamp,
            price=None,
        )
        return self.execute_request(request)

    def cancel_order(self, order_id: str) -> Order:
        """Cancel an active resting order on the underlying book."""
        return self._book.cancel_order(order_id)

    def cancel_owner_orders(self, owner_id: str) -> list[Order]:
        """Cancel all currently active resting orders belonging to ``owner_id``."""
        owner_order_ids = [
            order.order_id
            for order in self._book.active_orders()
            if order.owner_id == owner_id
        ]
        return [self._book.cancel_order(order_id) for order_id in owner_order_ids]

    def _can_match(self, incoming: Order, resting_price: Decimal) -> bool:
        """Return True if an incoming order crosses ``resting_price``."""
        if incoming.order_type == OrderType.MARKET:
            return True
        assert incoming.price is not None
        if incoming.side == OrderSide.BUY:
            return resting_price <= incoming.price
        return resting_price >= incoming.price

    def _best_opposite_order(self, incoming_side: OrderSide) -> Order | None:
        """Return the top-priority resting order on the opposite book side."""
        if incoming_side == OrderSide.BUY:
            return self._book.best_ask_order()
        return self._book.best_bid_order()

    def submit_order(self, order: Order) -> ExecutionResult:
        """Atomically match an incoming ``Order`` against resting liquidity.

        Matching rules:
        - BUY orders match against lowest asks first (FIFO at each price).
        - SELL orders match against highest bids first (FIFO at each price).
        - All trades execute at the resting order's price.
        - Unfilled MARKET remainders are cancelled; unfilled LIMIT remainders rest.
        - Self-trading between identical ``owner_id`` values is prevented using
          the configured ``SelfTradePreventionPolicy``.
        """
        if self._book.has_order(order.order_id):
            raise DuplicateOrderError(f"Duplicate order_id: {order.order_id}")
        if order.status != OrderStatus.NEW or order.filled_quantity != 0:
            raise InvalidOrderStateError(
                f"Incoming order {order.order_id} must have status=NEW and filled_quantity=0 "
                f"(got status={order.status.value}, filled={order.filled_quantity})."
            )
        if order.order_type == OrderType.LIMIT:
            assert order.price is not None
            self._book.validate_price_tick(order.price)

        snapshot = self._book.create_snapshot()
        prev_trade_counter = self._trade_counter
        prev_trades_len = len(self._trades)

        try:
            incoming_filled = 0
            incoming_remaining = order.original_quantity
            generated_trades: list[Trade] = []
            self_trade_prevented = False
            stp_policy = self._book.config.self_trade_prevention

            while incoming_remaining > 0:
                resting = self._best_opposite_order(order.side)
                if resting is None:
                    break
                assert resting.price is not None
                if not self._can_match(order, resting.price):
                    break

                if resting.owner_id == order.owner_id:
                    self_trade_prevented = True
                    if stp_policy == SelfTradePreventionPolicy.CANCEL_INCOMING:
                        logger.debug(
                            "STP (CANCEL_INCOMING): order %s blocked against resting %s (owner=%s)",
                            order.order_id,
                            resting.order_id,
                            order.owner_id,
                        )
                        break
                    # CANCEL_RESTING: remove resting self-order and continue matching.
                    logger.debug(
                        "STP (CANCEL_RESTING): cancelling resting %s for incoming %s (owner=%s)",
                        resting.order_id,
                        order.order_id,
                        order.owner_id,
                    )
                    self._book.cancel_order(resting.order_id)
                    continue

                fill_qty = min(incoming_remaining, resting.remaining_quantity)
                exec_price = resting.price
                buy_id = order.order_id if order.side == OrderSide.BUY else resting.order_id
                sell_id = resting.order_id if order.side == OrderSide.BUY else order.order_id

                trade = Trade(
                    trade_id=self._next_trade_id(),
                    buy_order_id=buy_id,
                    sell_order_id=sell_id,
                    execution_price=exec_price,
                    execution_quantity=fill_qty,
                    timestamp=order.timestamp,
                )
                self._book.apply_resting_fill(resting.order_id, fill_qty)
                generated_trades.append(trade)
                incoming_filled += fill_qty
                incoming_remaining -= fill_qty

            resting_flag = False
            cancelled_remainder = False

            if incoming_remaining == 0:
                final_status = OrderStatus.FILLED
                final_order = order.model_copy(
                    update={
                        "filled_quantity": incoming_filled,
                        "remaining_quantity": 0,
                        "status": final_status,
                    }
                )
                Order.model_validate(final_order.model_dump())
                self._book.record_terminal_order(final_order)
            elif (
                (self_trade_prevented and stp_policy == SelfTradePreventionPolicy.CANCEL_INCOMING)
                or order.order_type == OrderType.MARKET
            ):
                final_status = OrderStatus.CANCELLED
                final_order = order.model_copy(
                    update={
                        "filled_quantity": incoming_filled,
                        "remaining_quantity": incoming_remaining,
                        "status": final_status,
                    }
                )
                Order.model_validate(final_order.model_dump())
                self._book.record_terminal_order(final_order)
                cancelled_remainder = True
            else:
                final_status = (
                    OrderStatus.PARTIALLY_FILLED if incoming_filled > 0 else OrderStatus.NEW
                )
                final_order = order.model_copy(
                    update={
                        "filled_quantity": incoming_filled,
                        "remaining_quantity": incoming_remaining,
                        "status": final_status,
                    }
                )
                Order.model_validate(final_order.model_dump())
                self._book.add_limit_order(final_order)
                resting_flag = True

            self._trades.extend(generated_trades)

            logger.debug(
                "Executed %s (%s %s qty=%d) -> status=%s filled=%d remaining=%d trades=%d",
                final_order.order_id,
                final_order.side.value,
                final_order.order_type.value,
                final_order.original_quantity,
                final_order.status.value,
                final_order.filled_quantity,
                final_order.remaining_quantity,
                len(generated_trades),
            )

            return ExecutionResult(
                order=final_order,
                trades=tuple(generated_trades),
                filled_quantity=incoming_filled,
                remaining_quantity=incoming_remaining,
                resting=resting_flag,
                cancelled_remainder=cancelled_remainder,
                self_trade_prevented=self_trade_prevented,
            )
        except Exception:
            self._book.restore_snapshot(snapshot)
            self._trade_counter = prev_trade_counter
            del self._trades[prev_trades_len:]
            raise

