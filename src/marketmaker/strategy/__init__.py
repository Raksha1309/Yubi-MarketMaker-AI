"""Market-making strategy and dynamic quoting logic (separated from simulator)."""

from __future__ import annotations

from marketmaker.strategy.market_maker import (
    FixedSpreadMarketMaker,
    MarketMaker,
    to_execution_requests,
)
from marketmaker.strategy.models import (
    MarketMakingConfig,
    Quote,
    QuotePair,
    StrategyDecision,
    StrategyMode,
)
from marketmaker.strategy.quoting import (
    ceil_to_tick,
    compute_adaptive_half_spread,
    compute_reservation_price,
    floor_to_tick,
    generate_adaptive_quote_pair,
    generate_fixed_baseline_quote_pair,
)

__all__ = [
    "FixedSpreadMarketMaker",
    "MarketMaker",
    "MarketMakingConfig",
    "Quote",
    "QuotePair",
    "StrategyDecision",
    "StrategyMode",
    "ceil_to_tick",
    "compute_adaptive_half_spread",
    "compute_reservation_price",
    "floor_to_tick",
    "generate_adaptive_quote_pair",
    "generate_fixed_baseline_quote_pair",
    "to_execution_requests",
]
