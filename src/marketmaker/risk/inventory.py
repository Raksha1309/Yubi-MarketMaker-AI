"""Inventory accounting, cost-basis P&L tracking, and pre-trade risk limit checks."""

from __future__ import annotations

import math
from decimal import ROUND_FLOOR, Decimal

from marketmaker.logging_config import get_logger
from marketmaker.market.models import OrderSide
from marketmaker.orderbook.book import OrderBook
from marketmaker.orderbook.models import ExecutionResult, Trade
from marketmaker.risk.models import (
    DuplicateTradeError,
    InventoryConfig,
    InventorySnapshot,
    LimitCheckResult,
    RiskError,
    RiskLimitStatus,
)

logger = get_logger("risk.inventory")


class InventoryManager:
    """Tracks signed inventory, cash, average cost, P&L, exposure, and risk limits.

    Uses exact ``Decimal`` weighted-average cost-basis accounting and enforces
    exactly-once trade processing via ``trade_id`` deduplication.
    """

    def __init__(self, config: InventoryConfig | None = None) -> None:
        """Initialize the inventory manager with validated risk and cash settings."""
        self._config = config or InventoryConfig()
        self._cash: Decimal = self._config.initial_cash
        self._inventory: int = 0
        self._average_entry_price: Decimal = Decimal("0")
        self._realized_pnl: Decimal = Decimal("0")
        self._trade_count: int = 0
        self._buy_volume: int = 0
        self._sell_volume: int = 0
        self._processed_trade_ids: set[str] = set()

    @property
    def config(self) -> InventoryConfig:
        """Return the immutable ``InventoryConfig``."""
        return self._config

    @property
    def owner_id(self) -> str:
        """Return the participant owner_id tracked by this manager."""
        return self._config.owner_id

    @property
    def inventory(self) -> int:
        """Return current signed inventory (> 0 long, < 0 short, 0 flat)."""
        return self._inventory

    @property
    def cash(self) -> Decimal:
        """Return current cash balance."""
        return self._cash

    @property
    def average_entry_price(self) -> Decimal:
        """Return weighted-average entry price of the open position (0 when flat)."""
        return self._average_entry_price

    @property
    def realized_pnl(self) -> Decimal:
        """Return cumulative realized P&L across closed/reduced positions."""
        return self._realized_pnl

    @property
    def trade_count(self) -> int:
        """Return total count of unique processed trades."""
        return self._trade_count

    @property
    def processed_trade_ids(self) -> frozenset[str]:
        """Return an immutable view of processed trade IDs."""
        return frozenset(self._processed_trade_ids)

    def reset(self) -> None:
        """Reset all accounting state back to initial configuration."""
        self._cash = self._config.initial_cash
        self._inventory = 0
        self._average_entry_price = Decimal("0")
        self._realized_pnl = Decimal("0")
        self._trade_count = 0
        self._buy_volume = 0
        self._sell_volume = 0
        self._processed_trade_ids.clear()

    @staticmethod
    def _validate_mark_price(mark_price: Decimal) -> Decimal:
        """Validate a finite, strictly positive valuation mark price."""
        if not mark_price.is_finite() or mark_price <= Decimal("0"):
            raise ValueError(f"mark_price must be finite and > 0, got {mark_price}.")
        return mark_price

    def has_processed_trade(self, trade_id: str) -> bool:
        """Return True if ``trade_id`` has already been applied."""
        return trade_id in self._processed_trade_ids

    def process_fill(
        self,
        trade_id: str,
        side: OrderSide,
        price: Decimal,
        quantity: int,
        timestamp: float,
        *,
        raise_on_duplicate: bool = False,
    ) -> bool:
        """Apply a single executed fill exactly once using weighted-average cost basis.

        Executed fills are never rejected retroactively for limit breaches.

        Returns:
            True if the fill was newly processed; False if ``trade_id`` was already
            processed (when ``raise_on_duplicate=False``).
        """
        stripped_id = trade_id.strip()
        if not stripped_id:
            raise ValueError("trade_id must not be blank.")
        if not price.is_finite() or price <= Decimal("0"):
            raise ValueError(f"Execution price must be finite and > 0, got {price}.")
        if quantity <= 0:
            raise ValueError(f"Execution quantity must be > 0, got {quantity}.")
        if not math.isfinite(timestamp) or timestamp < 0.0:
            raise ValueError(f"timestamp must be finite and >= 0, got {timestamp}.")

        if stripped_id in self._processed_trade_ids:
            if raise_on_duplicate:
                raise DuplicateTradeError(f"Trade already processed: {stripped_id}")
            return False

        qty_dec = Decimal(quantity)
        notional = price * qty_dec
        signed_qty = quantity if side == OrderSide.BUY else -quantity

        if side == OrderSide.BUY:
            self._cash -= notional
            self._buy_volume += quantity
        else:
            self._cash += notional
            self._sell_volume += quantity

        old_inv = self._inventory
        old_avg = self._average_entry_price
        new_inv = old_inv + signed_qty

        if old_inv == 0:
            # Opening fresh position from flat.
            self._average_entry_price = price
        elif (old_inv > 0 and signed_qty > 0) or (old_inv < 0 and signed_qty < 0):
            # Increasing existing long or short position -> weighted average cost.
            total_cost = (Decimal(abs(old_inv)) * old_avg) + (qty_dec * price)
            self._average_entry_price = total_cost / Decimal(abs(new_inv))
        else:
            # Reducing, closing, or flipping through zero.
            closed_qty = min(abs(old_inv), quantity)
            if old_inv > 0:
                realized_delta = (price - old_avg) * Decimal(closed_qty)
            else:
                realized_delta = (old_avg - price) * Decimal(closed_qty)
            self._realized_pnl += realized_delta

            if new_inv == 0:
                self._average_entry_price = Decimal("0")
            elif (old_inv > 0 and new_inv < 0) or (old_inv < 0 and new_inv > 0):
                # Position flipped through zero; residual open position is at fill price.
                self._average_entry_price = price
            # Else partial reduction on same side: average_entry_price stays old_avg.

        self._inventory = new_inv
        self._trade_count += 1
        self._processed_trade_ids.add(stripped_id)

        logger.debug(
            "Processed fill %s (%s %d @ %s) -> inv=%d avg=%s cash=%s realized=%s",
            stripped_id,
            side.value,
            quantity,
            price,
            self._inventory,
            self._average_entry_price,
            self._cash,
            self._realized_pnl,
        )
        return True

    def process_trade(
        self,
        trade: Trade,
        order_book: OrderBook,
        *,
        raise_on_duplicate: bool = False,
    ) -> bool:
        """Inspect order ownership in ``order_book`` and process ``trade`` if ours.

        Returns:
            True if the trade belonged to ``owner_id`` and was newly applied;
            False if the trade did not involve ``owner_id`` or was a duplicate.
        """
        buy_order = order_book.get_order(trade.buy_order_id)
        sell_order = order_book.get_order(trade.sell_order_id)

        is_buyer = buy_order.owner_id == self._config.owner_id
        is_seller = sell_order.owner_id == self._config.owner_id

        if is_buyer and is_seller:
            raise RiskError(
                f"Self-trade detected in InventoryManager for owner={self._config.owner_id} "
                f"on trade={trade.trade_id}."
            )
        if not is_buyer and not is_seller:
            return False

        side = OrderSide.BUY if is_buyer else OrderSide.SELL
        return self.process_fill(
            trade_id=trade.trade_id,
            side=side,
            price=trade.execution_price,
            quantity=trade.execution_quantity,
            timestamp=trade.timestamp,
            raise_on_duplicate=raise_on_duplicate,
        )

    def process_execution_result(
        self,
        result: ExecutionResult,
        order_book: OrderBook,
        *,
        raise_on_duplicate: bool = False,
    ) -> int:
        """Process all trades in an ``ExecutionResult`` belonging to ``owner_id``."""
        applied = 0
        for trade in result.trades:
            if self.process_trade(trade, order_book, raise_on_duplicate=raise_on_duplicate):
                applied += 1
        return applied

    def unrealized_pnl(self, mark_price: Decimal) -> Decimal:
        """Return mark-to-market unrealized P&L for the open position."""
        mark = self._validate_mark_price(mark_price)
        if self._inventory == 0:
            return Decimal("0")
        return (mark - self._average_entry_price) * Decimal(self._inventory)

    def total_pnl(self, mark_price: Decimal) -> Decimal:
        """Return total P&L = realized_pnl + unrealized_pnl(mark_price)."""
        return self._realized_pnl + self.unrealized_pnl(mark_price)

    def equity(self, mark_price: Decimal) -> Decimal:
        """Return total account equity = cash + inventory * mark_price."""
        mark = self._validate_mark_price(mark_price)
        return self._cash + (Decimal(self._inventory) * mark)

    def signed_exposure(self, mark_price: Decimal) -> Decimal:
        """Return signed notional exposure = inventory * mark_price."""
        mark = self._validate_mark_price(mark_price)
        return Decimal(self._inventory) * mark

    def gross_exposure(self, mark_price: Decimal) -> Decimal:
        """Return gross notional exposure = abs(inventory) * mark_price."""
        mark = self._validate_mark_price(mark_price)
        return Decimal(abs(self._inventory)) * mark

    def snapshot(self, mark_price: Decimal) -> InventorySnapshot:
        """Return an immutable point-in-time accounting and exposure snapshot."""
        mark = self._validate_mark_price(mark_price)
        unrealized = self.unrealized_pnl(mark)
        realized = self._realized_pnl
        total = realized + unrealized
        signed_exp = Decimal(self._inventory) * mark
        gross_exp = abs(signed_exp)

        inv_util = Decimal(abs(self._inventory)) / Decimal(self._config.max_abs_inventory)
        exp_util = gross_exp / self._config.max_gross_exposure
        concentration = max(inv_util, exp_util)

        return InventorySnapshot(
            owner_id=self._config.owner_id,
            mark_price=mark,
            inventory=self._inventory,
            cash=self._cash,
            initial_cash=self._config.initial_cash,
            average_entry_price=self._average_entry_price,
            realized_pnl=realized,
            unrealized_pnl=unrealized,
            total_pnl=total,
            equity=self._cash + signed_exp,
            signed_exposure=signed_exp,
            gross_exposure=gross_exp,
            inventory_utilization=inv_util,
            exposure_utilization=exp_util,
            concentration_ratio=concentration,
            trade_count=self._trade_count,
            buy_volume=self._buy_volume,
            sell_volume=self._sell_volume,
        )

    def evaluate_limits(self, mark_price: Decimal) -> LimitCheckResult:
        """Evaluate current inventory, exposure, concentration, and loss limits."""
        snap = self.snapshot(mark_price)
        reasons: list[str] = []

        if snap.total_pnl <= -self._config.max_loss_limit:
            reasons.append(
                f"total_pnl ({snap.total_pnl}) breached max_loss_limit (-{self._config.max_loss_limit})."
            )
            return LimitCheckResult(
                status=RiskLimitStatus.LOSS_LIMIT,
                allowed=False,
                reasons=tuple(reasons),
            )

        limit_breached = False
        if abs(snap.inventory) >= self._config.max_abs_inventory:
            limit_breached = True
            reasons.append(
                f"abs(inventory) ({abs(snap.inventory)}) reached max_abs_inventory ({self._config.max_abs_inventory})."
            )
        if snap.gross_exposure >= self._config.max_gross_exposure:
            limit_breached = True
            reasons.append(
                f"gross_exposure ({snap.gross_exposure}) reached max_gross_exposure ({self._config.max_gross_exposure})."
            )
        if snap.concentration_ratio > self._config.max_concentration_ratio:
            limit_breached = True
            reasons.append(
                f"concentration_ratio ({snap.concentration_ratio}) exceeded max_concentration_ratio "
                f"({self._config.max_concentration_ratio})."
            )

        if limit_breached:
            return LimitCheckResult(
                status=RiskLimitStatus.INVENTORY_LIMIT,
                allowed=True,
                reasons=tuple(reasons),
            )

        warning = False
        if snap.inventory_utilization >= self._config.inventory_warning_ratio:
            warning = True
            reasons.append(
                f"inventory_utilization ({snap.inventory_utilization:.2f}) >= warning ({self._config.inventory_warning_ratio})."
            )
        if snap.exposure_utilization >= self._config.exposure_warning_ratio:
            warning = True
            reasons.append(
                f"exposure_utilization ({snap.exposure_utilization:.2f}) >= warning ({self._config.exposure_warning_ratio})."
            )
        loss_warn_threshold = -self._config.max_loss_limit * self._config.loss_warning_ratio
        if snap.total_pnl <= loss_warn_threshold:
            warning = True
            reasons.append(
                f"total_pnl ({snap.total_pnl}) reached loss warning ({loss_warn_threshold})."
            )

        if warning:
            return LimitCheckResult(
                status=RiskLimitStatus.INVENTORY_WARNING,
                allowed=True,
                reasons=tuple(reasons),
            )

        return LimitCheckResult(
            status=RiskLimitStatus.NORMAL,
            allowed=True,
            reasons=(),
        )

    def allowed_order_size(
        self,
        side: OrderSide,
        requested_quantity: int,
        mark_price: Decimal,
    ) -> int:
        """Compute maximum order quantity <= ``requested_quantity`` within pre-trade limits.

        Risk-reducing orders are permitted up to the point where they do not
        flip past the opposite limit.
        """
        if requested_quantity <= 0:
            raise ValueError(f"requested_quantity must be > 0, got {requested_quantity}.")
        mark = self._validate_mark_price(mark_price)

        if self.total_pnl(mark) <= -self._config.max_loss_limit:
            return 0

        # Effective max inventory bound considering max_abs_inventory, max_gross_exposure, and concentration.
        max_by_exposure = int(
            (self._config.max_gross_exposure / mark).to_integral_value(rounding=ROUND_FLOOR)
        )
        max_by_concentration = min(
            int(
                (Decimal(self._config.max_abs_inventory) * self._config.max_concentration_ratio)
                .to_integral_value(rounding=ROUND_FLOOR)
            ),
            int(
                ((self._config.max_gross_exposure * self._config.max_concentration_ratio) / mark)
                .to_integral_value(rounding=ROUND_FLOOR)
            ),
        )
        effective_max_abs = min(self._config.max_abs_inventory, max_by_exposure, max_by_concentration)

        if side == OrderSide.BUY:
            if self._inventory < 0 and effective_max_abs >= 0:
                # Can unwind short back to 0 and optionally go long up to effective_max_abs.
                headroom = (-self._inventory) + effective_max_abs
            else:
                headroom = max(0, effective_max_abs - self._inventory)
        else:
            if self._inventory > 0 and effective_max_abs >= 0:
                headroom = self._inventory + effective_max_abs
            else:
                headroom = max(0, effective_max_abs + self._inventory)

        return min(requested_quantity, max(0, headroom))

    def check_candidate_order(
        self,
        side: OrderSide,
        quantity: int,
        mark_price: Decimal,
    ) -> LimitCheckResult:
        """Evaluate whether submitting a new order of ``quantity`` on ``side`` is permitted."""
        if quantity <= 0:
            raise ValueError(f"quantity must be > 0, got {quantity}.")
        mark = self._validate_mark_price(mark_price)

        current_eval = self.evaluate_limits(mark)
        if current_eval.status == RiskLimitStatus.LOSS_LIMIT:
            return LimitCheckResult(
                status=RiskLimitStatus.LOSS_LIMIT,
                allowed=False,
                reasons=current_eval.reasons,
            )

        max_allowed = self.allowed_order_size(side, quantity, mark)
        if quantity > max_allowed:
            return LimitCheckResult(
                status=RiskLimitStatus.INVENTORY_LIMIT,
                allowed=False,
                reasons=(
                    f"{side.value} order quantity ({quantity}) exceeds remaining pre-trade "
                    f"limit headroom ({max_allowed}) at inventory={self._inventory}.",
                ),
            )

        return LimitCheckResult(
            status=current_eval.status,
            allowed=True,
            reasons=current_eval.reasons,
        )

