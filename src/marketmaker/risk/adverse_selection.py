"""Post-trade markout adverse-selection detector with strict no-look-ahead guarantees."""

from __future__ import annotations

from collections import deque
from decimal import Decimal

from marketmaker.logging_config import get_logger
from marketmaker.market.models import OrderSide
from marketmaker.orderbook.book import OrderBook
from marketmaker.orderbook.models import Trade
from marketmaker.risk.models import (
    AdverseSelectionConfig,
    AdverseSelectionSnapshot,
    LookAheadError,
    MarkoutRecord,
    PendingFillObservation,
    RiskError,
)

logger = get_logger("risk.adverse_selection")


class AdverseSelectionDetector:
    """Detects toxic / informed order flow via delayed post-trade markouts.

    Markout formula:
        markout = side_sign * (future_mid_price - mid_price_at_fill)
    where BUY -> +1 and SELL -> -1.

    Fills are only evaluated once ``current_step >= fill_step + markout_horizon_steps``,
    preventing look-ahead bias. The detector is strictly read-only with respect
    to the order book.
    """

    def __init__(
        self,
        config: AdverseSelectionConfig | None = None,
        owner_id: str = "market_maker",
    ) -> None:
        """Initialize the adverse selection detector."""
        self._config = config or AdverseSelectionConfig()
        stripped_owner = owner_id.strip()
        if not stripped_owner:
            raise ValueError("owner_id must not be blank.")
        self._owner_id = stripped_owner

        self._current_step: int = 0
        self._pending: deque[PendingFillObservation] = deque()
        self._recorded_trade_ids: set[str] = set()
        self._history: list[MarkoutRecord] = []

        self._rolling: deque[MarkoutRecord] = deque(maxlen=self._config.rolling_window)
        self._buy_rolling: deque[MarkoutRecord] = deque(maxlen=self._config.rolling_window)
        self._sell_rolling: deque[MarkoutRecord] = deque(maxlen=self._config.rolling_window)

        self._ewma_markout: Decimal = Decimal("0")
        self._ewma_initialized: bool = False
        self._buy_ewma_markout: Decimal = Decimal("0")
        self._buy_ewma_initialized: bool = False
        self._sell_ewma_markout: Decimal = Decimal("0")
        self._sell_ewma_initialized: bool = False

        self._consecutive_adverse: int = 0
        self._buy_consecutive_adverse: int = 0
        self._sell_consecutive_adverse: int = 0

    @property
    def config(self) -> AdverseSelectionConfig:
        """Return the immutable ``AdverseSelectionConfig``."""
        return self._config

    @property
    def owner_id(self) -> str:
        """Return the tracked participant owner_id."""
        return self._owner_id

    @property
    def current_step(self) -> int:
        """Return the latest observed simulation step."""
        return self._current_step

    @property
    def pending_observations(self) -> tuple[PendingFillObservation, ...]:
        """Return fills currently awaiting horizon maturity."""
        return tuple(self._pending)

    @property
    def history(self) -> tuple[MarkoutRecord, ...]:
        """Return all finalized historical markout records."""
        return tuple(self._history)

    def reset(self) -> None:
        """Reset all pending and finalized markout state."""
        self._current_step = 0
        self._pending.clear()
        self._recorded_trade_ids.clear()
        self._history.clear()
        self._rolling.clear()
        self._buy_rolling.clear()
        self._sell_rolling.clear()
        self._ewma_markout = Decimal("0")
        self._ewma_initialized = False
        self._buy_ewma_markout = Decimal("0")
        self._buy_ewma_initialized = False
        self._sell_ewma_markout = Decimal("0")
        self._sell_ewma_initialized = False
        self._consecutive_adverse = 0
        self._buy_consecutive_adverse = 0
        self._sell_consecutive_adverse = 0

    def record_fill(
        self,
        trade_id: str,
        side: OrderSide,
        quantity: int,
        fill_step: int,
        fill_timestamp: float,
        mid_price_at_fill: Decimal,
    ) -> bool:
        """Enqueue a newly executed fill for future markout evaluation.

        Does NOT evaluate the fill immediately; evaluation is deferred until
        ``observe_market`` reaches ``fill_step + markout_horizon_steps``.
        """
        stripped_id = trade_id.strip()
        if not stripped_id:
            raise ValueError("trade_id must not be blank.")
        if fill_step < 0:
            raise ValueError(f"fill_step must be >= 0, got {fill_step}.")
        if fill_step < self._current_step:
            raise LookAheadError(
                f"Cannot record fill at past step {fill_step} when current_step is {self._current_step}."
            )
        if not mid_price_at_fill.is_finite() or mid_price_at_fill <= Decimal("0"):
            raise ValueError(f"mid_price_at_fill must be finite and > 0, got {mid_price_at_fill}.")

        if stripped_id in self._recorded_trade_ids:
            return False

        target_step = fill_step + self._config.markout_horizon_steps
        obs = PendingFillObservation(
            trade_id=stripped_id,
            side=side,
            quantity=quantity,
            fill_step=fill_step,
            target_step=target_step,
            fill_timestamp=fill_timestamp,
            mid_price_at_fill=mid_price_at_fill,
        )
        self._pending.append(obs)
        self._recorded_trade_ids.add(stripped_id)
        return True

    def record_trade(
        self,
        trade: Trade,
        order_book: OrderBook,
        fill_step: int,
        mid_price_at_fill: Decimal,
    ) -> bool:
        """Inspect read-only order ownership in ``order_book`` and enqueue our fill."""
        buy_order = order_book.get_order(trade.buy_order_id)
        sell_order = order_book.get_order(trade.sell_order_id)

        is_buyer = buy_order.owner_id == self._owner_id
        is_seller = sell_order.owner_id == self._owner_id
        if is_buyer and is_seller:
            raise RiskError(f"Self-trade encountered on trade {trade.trade_id}.")
        if not is_buyer and not is_seller:
            return False

        side = OrderSide.BUY if is_buyer else OrderSide.SELL
        return self.record_fill(
            trade_id=trade.trade_id,
            side=side,
            quantity=trade.execution_quantity,
            fill_step=fill_step,
            fill_timestamp=trade.timestamp,
            mid_price_at_fill=mid_price_at_fill,
        )

    def _update_ewma(self, current: Decimal, initialized: bool, value: Decimal) -> Decimal:
        """Update EWMA using the exact first observation as initial seed."""
        if not initialized:
            return value
        alpha = self._config.ewma_alpha
        return (alpha * value) + ((Decimal("1") - alpha) * current)

    def observe_market(self, step: int, mid_price: Decimal) -> list[MarkoutRecord]:
        """Advance observed market time to ``step`` and finalize matured markouts.

        Handles delayed observations gracefully: if ``step`` advances past
        multiple pending horizons, all pending fills with ``target_step <= step``
        are finalized using the current observed ``mid_price``.
        """
        if step < self._current_step:
            raise LookAheadError(
                f"Observation step {step} precedes current_step {self._current_step}."
            )
        if not mid_price.is_finite() or mid_price <= Decimal("0"):
            raise ValueError(f"mid_price must be finite and > 0, got {mid_price}.")

        self._current_step = step
        evaluated: list[MarkoutRecord] = []

        while self._pending and self._pending[0].target_step <= step:
            obs = self._pending.popleft()
            side_sign = Decimal("1") if obs.side == OrderSide.BUY else Decimal("-1")
            markout = side_sign * (mid_price - obs.mid_price_at_fill)
            is_adverse = markout < self._config.adverse_markout_threshold

            record = MarkoutRecord(
                trade_id=obs.trade_id,
                side=obs.side,
                quantity=obs.quantity,
                fill_step=obs.fill_step,
                evaluated_step=step,
                mid_price_at_fill=obs.mid_price_at_fill,
                future_mid_price=mid_price,
                markout=markout,
                is_adverse=is_adverse,
            )

            self._history.append(record)
            self._rolling.append(record)
            self._ewma_markout = self._update_ewma(
                self._ewma_markout, self._ewma_initialized, markout
            )
            self._ewma_initialized = True
            self._consecutive_adverse = self._consecutive_adverse + 1 if is_adverse else 0

            if obs.side == OrderSide.BUY:
                self._buy_rolling.append(record)
                self._buy_ewma_markout = self._update_ewma(
                    self._buy_ewma_markout, self._buy_ewma_initialized, markout
                )
                self._buy_ewma_initialized = True
                self._buy_consecutive_adverse = (
                    self._buy_consecutive_adverse + 1 if is_adverse else 0
                )
            else:
                self._sell_rolling.append(record)
                self._sell_ewma_markout = self._update_ewma(
                    self._sell_ewma_markout, self._sell_ewma_initialized, markout
                )
                self._sell_ewma_initialized = True
                self._sell_consecutive_adverse = (
                    self._sell_consecutive_adverse + 1 if is_adverse else 0
                )

            evaluated.append(record)
            logger.debug(
                "Finalized markout %s (%s) step=%d->%d fill_mid=%s future_mid=%s markout=%s adverse=%s",
                record.trade_id,
                record.side.value,
                record.fill_step,
                record.evaluated_step,
                record.mid_price_at_fill,
                record.future_mid_price,
                record.markout,
                record.is_adverse,
            )

        return evaluated

    def _compute_window_metrics(
        self,
        records: deque[MarkoutRecord],
        ewma_value: Decimal,
        consecutive_adverse: int,
    ) -> tuple[Decimal, Decimal, bool, Decimal]:
        """Compute (mean_markout, adverse_freq, sustained_toxicity, toxicity_score)."""
        count = len(records)
        if count == 0:
            return Decimal("0"), Decimal("0"), False, Decimal("0")

        mean_markout = sum((r.markout for r in records), Decimal("0")) / Decimal(count)
        adverse_count = sum(1 for r in records if r.is_adverse)
        adverse_freq = Decimal(adverse_count) / Decimal(count)

        min_samples = self._config.min_samples_for_toxicity
        sustained = (
            consecutive_adverse >= self._config.sustained_adverse_streak
            or (
                count >= min_samples
                and adverse_freq >= Decimal("0.70")
                and ewma_value < self._config.adverse_markout_threshold
            )
        )

        loss_norm = min(
            Decimal("1"),
            max(Decimal("0"), -ewma_value) / self._config.markout_scale,
        )
        raw_score = (Decimal("0.5") * adverse_freq) + (Decimal("0.5") * loss_norm)
        if sustained:
            raw_score = min(Decimal("1"), raw_score + Decimal("0.15"))

        sample_weight = min(Decimal("1"), Decimal(count) / Decimal(min_samples))
        toxicity = min(Decimal("1"), max(Decimal("0"), raw_score * sample_weight))
        return mean_markout, adverse_freq, sustained, toxicity

    def snapshot(self) -> AdverseSelectionSnapshot:
        """Return finalized historical adverse-selection statistics without look-ahead."""
        rolling_mean, adverse_freq, sustained, toxicity = self._compute_window_metrics(
            self._rolling,
            self._ewma_markout,
            self._consecutive_adverse,
        )
        _, buy_adverse_freq, _, buy_toxicity = self._compute_window_metrics(
            self._buy_rolling,
            self._buy_ewma_markout,
            self._buy_consecutive_adverse,
        )
        _, sell_adverse_freq, _, sell_toxicity = self._compute_window_metrics(
            self._sell_rolling,
            self._sell_ewma_markout,
            self._sell_consecutive_adverse,
        )

        return AdverseSelectionSnapshot(
            current_step=self._current_step,
            pending_count=len(self._pending),
            evaluated_count=len(self._history),
            rolling_count=len(self._rolling),
            rolling_mean_markout=rolling_mean,
            ewma_markout=self._ewma_markout,
            adverse_frequency=adverse_freq,
            consecutive_adverse_count=self._consecutive_adverse,
            sustained_toxicity=sustained,
            toxicity_score=toxicity,
            buy_ewma_markout=self._buy_ewma_markout,
            sell_ewma_markout=self._sell_ewma_markout,
            buy_adverse_frequency=buy_adverse_freq,
            sell_adverse_frequency=sell_adverse_freq,
            buy_toxicity_score=buy_toxicity,
            sell_toxicity_score=sell_toxicity,
        )

