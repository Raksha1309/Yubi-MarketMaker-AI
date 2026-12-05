"""Market-maker strategy interface decoupled from simulation and execution."""

from __future__ import annotations

from decimal import Decimal

from marketmaker.logging_config import get_logger
from marketmaker.market.models import MarketState
from marketmaker.orderbook.models import ExecutionRequest, OrderType
from marketmaker.strategy.models import (
    MarketMakingConfig,
    QuotePair,
    StrategyDecision,
    StrategyMode,
)
from marketmaker.strategy.quoting import (
    generate_adaptive_quote_pair,
    generate_fixed_baseline_quote_pair,
)

logger = get_logger("strategy.market_maker")


class MarketMaker:
    """Deterministic market-making agent producing bid/ask quotes from MarketState.

    Supports both ``StrategyMode.ADAPTIVE`` (Avellaneda-Stoikov inventory skew
    plus volatility-scaled spread) and ``StrategyMode.FIXED_BASELINE`` (fixed
    symmetric half-spread around mid-price).
    """

    def __init__(self, config: MarketMakingConfig | None = None) -> None:
        """Initialize the market maker with validated strategy configuration."""
        self._config = config or MarketMakingConfig()

    @property
    def config(self) -> MarketMakingConfig:
        """Return the active immutable ``MarketMakingConfig``."""
        return self._config

    def decide(self, market_state: MarketState, inventory: int) -> StrategyDecision:
        """Compute a deterministic quoting decision from public market state and inventory.

        Args:
            market_state: Current immutable ``MarketState`` from the market feed.
            inventory: Current signed inventory position (positive=long, negative=short).

        Returns:
            A ``StrategyDecision`` containing the ``QuotePair`` and pricing diagnostics.
        """
        mid_price = Decimal(str(market_state.mid_price))
        volatility = Decimal(str(market_state.volatility))

        if self._config.strategy_mode == StrategyMode.ADAPTIVE:
            quote_pair, inventory_skew, vol_component = generate_adaptive_quote_pair(
                mid_price=mid_price,
                volatility=volatility,
                inventory=inventory,
                config=self._config,
            )
        else:
            quote_pair, inventory_skew, vol_component = generate_fixed_baseline_quote_pair(
                mid_price=mid_price,
                volatility=volatility,
                inventory=inventory,
                config=self._config,
            )

        decision = StrategyDecision(
            strategy_mode=self._config.strategy_mode,
            quote_pair=quote_pair,
            step=market_state.step,
            timestamp=market_state.timestamp,
            regime=market_state.regime,
            inventory_skew=inventory_skew,
            volatility_spread_component=vol_component,
        )
        logger.debug(
            "Step %d (%s) | mode=%s | inv=%d | mid=%s | R=%s | H=%s | bid=%s | ask=%s",
            decision.step,
            decision.regime.value,
            decision.strategy_mode.value,
            inventory,
            quote_pair.mid_price,
            quote_pair.reservation_price,
            quote_pair.half_spread,
            quote_pair.bid.price,
            quote_pair.ask.price,
        )
        return decision

    def generate_quotes(self, market_state: MarketState, inventory: int) -> QuotePair:
        """Generate a validated ``QuotePair`` for the given ``MarketState`` and inventory."""
        return self.decide(market_state, inventory).quote_pair


class FixedSpreadMarketMaker(MarketMaker):
    """Convenience wrapper enforcing ``StrategyMode.FIXED_BASELINE``."""

    def __init__(self, config: MarketMakingConfig | None = None) -> None:
        base_config = config or MarketMakingConfig(strategy_mode=StrategyMode.FIXED_BASELINE)
        baseline_config = base_config.model_copy(update={"strategy_mode": StrategyMode.FIXED_BASELINE})
        super().__init__(MarketMakingConfig.model_validate(baseline_config.model_dump()))


def to_execution_requests(
    quote_pair: QuotePair,
    owner_id: str,
    bid_order_id: str,
    ask_order_id: str,
    timestamp: float,
) -> tuple[ExecutionRequest, ExecutionRequest]:
    """Convert a ``QuotePair`` into two LIMIT ``ExecutionRequest``s for the execution engine.

    This adapter lives outside quote generation so strategy math stays completely
    decoupled from order book and execution mechanics.
    """
    bid_request = ExecutionRequest(
        order_id=bid_order_id,
        owner_id=owner_id,
        side=quote_pair.bid.side,
        order_type=OrderType.LIMIT,
        quantity=quote_pair.bid.quantity,
        timestamp=timestamp,
        price=quote_pair.bid.price,
    )
    ask_request = ExecutionRequest(
        order_id=ask_order_id,
        owner_id=owner_id,
        side=quote_pair.ask.side,
        order_type=OrderType.LIMIT,
        quantity=quote_pair.ask.quantity,
        timestamp=timestamp,
        price=quote_pair.ask.price,
    )
    return bid_request, ask_request

