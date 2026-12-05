"""Combined Risk Decision Engine and Stage 2/3 integration coordinator."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from marketmaker.logging_config import get_logger
from marketmaker.market.models import MarketState, OrderSide
from marketmaker.orderbook.execution import ExecutionEngine
from marketmaker.orderbook.models import ExecutionRequest, ExecutionResult, Order, OrderType, Trade
from marketmaker.risk.adverse_selection import AdverseSelectionDetector
from marketmaker.risk.inventory import InventoryManager
from marketmaker.risk.models import (
    AdverseSelectionSnapshot,
    RiskAction,
    RiskDecision,
    RiskDecisionConfig,
    RiskLimitStatus,
)
from marketmaker.strategy.market_maker import MarketMaker
from marketmaker.strategy.models import QuotePair
from marketmaker.strategy.quoting import ceil_to_tick, floor_to_tick

logger = get_logger("risk.engine")


class RiskCycleResult(BaseModel):
    """Structured result of one risk-evaluated quoting cycle."""

    model_config = ConfigDict(frozen=True)

    risk_decision: RiskDecision
    quote_pair: QuotePair | None = None
    cancelled_orders: tuple[Order, ...] = ()
    submitted_requests: tuple[ExecutionRequest, ...] = ()
    execution_results: tuple[ExecutionResult, ...] = ()


class RiskDecisionEngine:
    """Combines inventory, exposure, P&L, loss limits, and adverse selection into risk actions.

    Strictly separated from execution: produces deterministic ``RiskDecision``
    objects without mutating the order book or immutable strategy models.
    """

    def __init__(self, config: RiskDecisionConfig | None = None) -> None:
        """Initialize the risk decision engine."""
        self._config = config or RiskDecisionConfig()
        self._kill_switch_latched = False

    @property
    def config(self) -> RiskDecisionConfig:
        """Return immutable ``RiskDecisionConfig``."""
        return self._config

    @property
    def kill_switch_latched(self) -> bool:
        """Return True if the kill switch has been latched by a loss breach."""
        return self._kill_switch_latched

    def reset(self) -> None:
        """Clear latched kill switch state."""
        self._kill_switch_latched = False

    def evaluate(
        self,
        inventory_manager: InventoryManager,
        mark_price: Decimal,
        adverse_snapshot: AdverseSelectionSnapshot | None = None,
        *,
        toxicity_warning_threshold: Decimal = Decimal("0.45"),
        side_pause_threshold: Decimal = Decimal("0.75"),
        critical_toxicity_threshold: Decimal = Decimal("0.88"),
    ) -> RiskDecision:
        """Deterministically evaluate portfolio limits and toxicity into a ``RiskDecision``."""
        limit_eval = inventory_manager.evaluate_limits(mark_price)
        inv = inventory_manager.inventory
        inv_cfg = inventory_manager.config

        toxicity = adverse_snapshot.toxicity_score if adverse_snapshot is not None else Decimal("0")
        buy_tox = adverse_snapshot.buy_toxicity_score if adverse_snapshot is not None else Decimal("0")
        sell_tox = adverse_snapshot.sell_toxicity_score if adverse_snapshot is not None else Decimal("0")
        sustained = adverse_snapshot.sustained_toxicity if adverse_snapshot is not None else False

        reasons: list[str] = list(limit_eval.reasons)

        # 1. Highest precedence: LOSS_LIMIT / latched KILL_SWITCH.
        if self._kill_switch_latched or limit_eval.status == RiskLimitStatus.LOSS_LIMIT:
            if self._config.latch_kill_switch:
                self._kill_switch_latched = True
            if self._kill_switch_latched and limit_eval.status != RiskLimitStatus.LOSS_LIMIT:
                reasons.append("Kill switch remains latched from prior LOSS_LIMIT breach.")
            return RiskDecision(
                primary_action=RiskAction.KILL_SWITCH,
                actions=(RiskAction.KILL_SWITCH,),
                limit_status=RiskLimitStatus.LOSS_LIMIT,
                allow_bid=False,
                allow_ask=False,
                max_bid_size=0,
                max_ask_size=0,
                spread_multiplier=Decimal("1"),
                size_multiplier=Decimal("1"),
                cancel_existing_quotes=True,
                kill_switch_active=True,
                toxicity_score=toxicity,
                reasons=tuple(reasons),
            )

        # 2. Compute remaining pre-trade headroom per side so newly accepted quotes cannot breach limits.
        large_sentinel = inv_cfg.max_abs_inventory * 10 + 1_000_000
        bid_headroom = inventory_manager.allowed_order_size(OrderSide.BUY, large_sentinel, mark_price)
        ask_headroom = inventory_manager.allowed_order_size(OrderSide.SELL, large_sentinel, mark_price)

        allow_bid = bid_headroom > 0
        allow_ask = ask_headroom > 0
        actions: list[RiskAction] = []

        # 3. Critical sustained toxicity halts all quoting (without permanent loss latch).
        if toxicity >= critical_toxicity_threshold or (
            sustained and toxicity >= side_pause_threshold and buy_tox >= side_pause_threshold and sell_tox >= side_pause_threshold
        ):
            reasons.append(f"Critical adverse selection toxicity ({toxicity}) >= {critical_toxicity_threshold}.")
            return RiskDecision(
                primary_action=RiskAction.CANCEL_QUOTES,
                actions=(RiskAction.CANCEL_QUOTES,),
                limit_status=limit_eval.status,
                allow_bid=False,
                allow_ask=False,
                max_bid_size=0,
                max_ask_size=0,
                spread_multiplier=self._config.toxicity_spread_multiplier,
                size_multiplier=self._config.toxicity_size_multiplier,
                cancel_existing_quotes=True,
                kill_switch_active=False,
                toxicity_score=toxicity,
                reasons=tuple(reasons),
            )

        # 4. Side-specific pauses from inventory/exposure bounds or toxic one-sided flow.
        if not allow_bid:
            actions.append(RiskAction.PAUSE_BUY)
            reasons.append(f"BUY side paused at inventory={inv} (headroom=0).")
        elif buy_tox >= side_pause_threshold:
            allow_bid = False
            bid_headroom = 0
            actions.append(RiskAction.PAUSE_BUY)
            reasons.append(f"BUY side paused due to toxic BUY markouts ({buy_tox}).")

        if not allow_ask:
            actions.append(RiskAction.PAUSE_SELL)
            reasons.append(f"SELL side paused at inventory={inv} (headroom=0).")
        elif sell_tox >= side_pause_threshold:
            allow_ask = False
            ask_headroom = 0
            actions.append(RiskAction.PAUSE_SELL)
            reasons.append(f"SELL side paused due to toxic SELL markouts ({sell_tox}).")

        # 5. Spread widening & size reduction under warnings or elevated toxicity.
        spread_multiplier = Decimal("1")
        size_multiplier = Decimal("1")

        if toxicity >= toxicity_warning_threshold or sustained:
            spread_multiplier = max(spread_multiplier, self._config.toxicity_spread_multiplier)
            size_multiplier = min(size_multiplier, self._config.toxicity_size_multiplier)
            if RiskAction.WIDEN_SPREAD not in actions:
                actions.append(RiskAction.WIDEN_SPREAD)
            if RiskAction.REDUCE_QUOTE_SIZE not in actions:
                actions.append(RiskAction.REDUCE_QUOTE_SIZE)
            reasons.append(f"Elevated adverse selection toxicity ({toxicity}); widening spread & reducing size.")

        if limit_eval.status in {RiskLimitStatus.INVENTORY_WARNING, RiskLimitStatus.INVENTORY_LIMIT}:
            spread_multiplier = max(spread_multiplier, self._config.warning_spread_multiplier)
            size_multiplier = min(size_multiplier, self._config.warning_size_multiplier)
            if RiskAction.REDUCE_QUOTE_SIZE not in actions:
                actions.append(RiskAction.REDUCE_QUOTE_SIZE)
            if RiskAction.WIDEN_SPREAD not in actions:
                actions.append(RiskAction.WIDEN_SPREAD)

        # 6. Determine deterministic primary action.
        cancel_existing = False
        if not allow_bid and not allow_ask:
            primary = RiskAction.CANCEL_QUOTES
            cancel_existing = True
            if RiskAction.CANCEL_QUOTES not in actions:
                actions.insert(0, RiskAction.CANCEL_QUOTES)
        elif RiskAction.PAUSE_BUY in actions:
            primary = RiskAction.PAUSE_BUY
        elif RiskAction.PAUSE_SELL in actions:
            primary = RiskAction.PAUSE_SELL
        elif RiskAction.WIDEN_SPREAD in actions and (
            toxicity >= toxicity_warning_threshold or sustained
        ):
            primary = RiskAction.WIDEN_SPREAD
        elif RiskAction.REDUCE_QUOTE_SIZE in actions:
            primary = RiskAction.REDUCE_QUOTE_SIZE
        else:
            primary = RiskAction.NORMAL
            actions = [RiskAction.NORMAL]

        return RiskDecision(
            primary_action=primary,
            actions=tuple(actions),
            limit_status=limit_eval.status,
            allow_bid=allow_bid,
            allow_ask=allow_ask,
            max_bid_size=bid_headroom if allow_bid else 0,
            max_ask_size=ask_headroom if allow_ask else 0,
            spread_multiplier=spread_multiplier,
            size_multiplier=size_multiplier,
            cancel_existing_quotes=cancel_existing,
            kill_switch_active=False,
            toxicity_score=toxicity,
            reasons=tuple(reasons),
        )


def build_risk_adjusted_requests(
    quote_pair: QuotePair,
    decision: RiskDecision,
    owner_id: str,
    bid_order_id: str,
    ask_order_id: str,
    timestamp: float,
    tick_size: Decimal,
) -> tuple[ExecutionRequest | None, ExecutionRequest | None]:
    """Apply a ``RiskDecision`` to an immutable ``QuotePair`` to produce valid ``ExecutionRequest``s.

    Never mutates ``quote_pair``. Preserves tick alignment, positive prices, and
    strict ``bid < ask`` ordering when both sides are enabled.
    """
    if decision.kill_switch_active or decision.cancel_existing_quotes:
        return None, None

    if decision.spread_multiplier > Decimal("1"):
        scaled_half = quote_pair.half_spread * decision.spread_multiplier
        raw_bid = quote_pair.reservation_price - scaled_half
        raw_ask = quote_pair.reservation_price + scaled_half
        bid_price = max(tick_size, floor_to_tick(raw_bid, tick_size))
        ask_price = max(bid_price + tick_size, ceil_to_tick(raw_ask, tick_size))
    else:
        bid_price = quote_pair.bid.price
        ask_price = quote_pair.ask.price

    bid_req: ExecutionRequest | None = None
    if decision.allow_bid:
        scaled_bid_qty = max(
            1,
            int((Decimal(quote_pair.bid.quantity) * decision.size_multiplier)),
        )
        if decision.max_bid_size is not None:
            scaled_bid_qty = min(scaled_bid_qty, decision.max_bid_size)
        if scaled_bid_qty > 0:
            bid_req = ExecutionRequest(
                order_id=bid_order_id,
                owner_id=owner_id,
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT,
                quantity=scaled_bid_qty,
                timestamp=timestamp,
                price=bid_price,
            )

    ask_req: ExecutionRequest | None = None
    if decision.allow_ask:
        scaled_ask_qty = max(
            1,
            int((Decimal(quote_pair.ask.quantity) * decision.size_multiplier)),
        )
        if decision.max_ask_size is not None:
            scaled_ask_qty = min(scaled_ask_qty, decision.max_ask_size)
        if scaled_ask_qty > 0:
            ask_req = ExecutionRequest(
                order_id=ask_order_id,
                owner_id=owner_id,
                side=OrderSide.SELL,
                order_type=OrderType.LIMIT,
                quantity=scaled_ask_qty,
                timestamp=timestamp,
                price=ask_price,
            )

    return bid_req, ask_req


class RiskManagedAgentCoordinator:
    """Integrates MarketMaker (Stage 3), Risk/Inventory/AS (Stage 4), and ExecutionEngine (Stage 2)."""

    def __init__(
        self,
        strategy: MarketMaker,
        inventory_manager: InventoryManager,
        adverse_detector: AdverseSelectionDetector,
        risk_engine: RiskDecisionEngine,
    ) -> None:
        """Initialize the risk-managed quoting coordinator."""
        self.strategy = strategy
        self.inventory_manager = inventory_manager
        self.adverse_detector = adverse_detector
        self.risk_engine = risk_engine
        self._quote_counter = 0

    def record_trades(
        self,
        trades: Sequence[Trade],
        execution_engine: ExecutionEngine,
        step: int,
        mid_price: Decimal,
    ) -> int:
        """Process external or matching trades belonging to this agent exactly once."""
        applied = 0
        book = execution_engine.order_book
        for trade in trades:
            if self.inventory_manager.process_trade(trade, book):
                self.adverse_detector.record_trade(trade, book, fill_step=step, mid_price_at_fill=mid_price)
                applied += 1
        return applied

    def step_quote_and_execute(
        self,
        market_state: MarketState,
        execution_engine: ExecutionEngine,
    ) -> RiskCycleResult:
        """Run one risk-gated quote refresh cycle without bypassing ExecutionEngine."""
        mark_price = Decimal(str(market_state.mid_price))
        owner_id = self.inventory_manager.owner_id

        # 1. Advance adverse-selection clock using only currently observed mid_price.
        self.adverse_detector.observe_market(market_state.step, mark_price)
        as_snap = self.adverse_detector.snapshot()
        as_cfg = self.adverse_detector.config

        # 2. Evaluate risk controls before generating or submitting new quotes.
        decision = self.risk_engine.evaluate(
            inventory_manager=self.inventory_manager,
            mark_price=mark_price,
            adverse_snapshot=as_snap,
            toxicity_warning_threshold=as_cfg.toxicity_warning_threshold,
            side_pause_threshold=as_cfg.side_pause_threshold,
            critical_toxicity_threshold=as_cfg.critical_toxicity_threshold,
        )

        # 3. Cancel any outstanding resting quotes cleanly via ExecutionEngine.
        cancelled = tuple(execution_engine.cancel_owner_orders(owner_id))

        if decision.kill_switch_active or decision.cancel_existing_quotes:
            logger.warning(
                "Step %d | owner=%s | action=%s | quotes halted & cancelled (%d cancelled)",
                market_state.step,
                owner_id,
                decision.primary_action.value,
                len(cancelled),
            )
            return RiskCycleResult(
                risk_decision=decision,
                quote_pair=None,
                cancelled_orders=cancelled,
                submitted_requests=(),
                execution_results=(),
            )

        # 4. Generate candidate QuotePair from strategy (adaptive or fixed baseline).
        quote_pair = self.strategy.generate_quotes(
            market_state=market_state,
            inventory=self.inventory_manager.inventory,
        )

        self._quote_counter += 1
        bid_req, ask_req = build_risk_adjusted_requests(
            quote_pair=quote_pair,
            decision=decision,
            owner_id=owner_id,
            bid_order_id=f"{owner_id}-bid-{market_state.step}-{self._quote_counter}",
            ask_order_id=f"{owner_id}-ask-{market_state.step}-{self._quote_counter}",
            timestamp=market_state.timestamp,
            tick_size=self.strategy.config.tick_size,
        )

        requests: list[ExecutionRequest] = []
        results: list[ExecutionResult] = []
        for req in (bid_req, ask_req):
            if req is not None:
                requests.append(req)
                res = execution_engine.execute_request(req)
                results.append(res)
                self.record_trades(
                    res.trades,
                    execution_engine=execution_engine,
                    step=market_state.step,
                    mid_price=mark_price,
                )

        return RiskCycleResult(
            risk_decision=decision,
            quote_pair=quote_pair,
            cancelled_orders=cancelled,
            submitted_requests=tuple(requests),
            execution_results=tuple(results),
        )

