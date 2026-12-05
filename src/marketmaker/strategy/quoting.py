"""Pure Decimal quoting formulas for adaptive and fixed-spread strategies."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from marketmaker.market.models import OrderSide
from marketmaker.strategy.models import MarketMakingConfig, Quote, QuotePair


def _validate_market_inputs(mid_price: Decimal, volatility: Decimal) -> None:
    """Validate finite strictly positive mid-price and volatility inputs."""
    if not mid_price.is_finite() or mid_price <= Decimal("0"):
        raise ValueError(f"mid_price must be finite and > 0, got {mid_price}.")
    if not volatility.is_finite() or volatility <= Decimal("0"):
        raise ValueError(f"volatility must be finite and > 0, got {volatility}.")


def floor_to_tick(price: Decimal, tick_size: Decimal) -> Decimal:
    """Round ``price`` DOWN to the nearest multiple of ``tick_size``."""
    if not price.is_finite():
        raise ValueError(f"price must be finite, got {price}.")
    if not tick_size.is_finite() or tick_size <= Decimal("0"):
        raise ValueError(f"tick_size must be finite and > 0, got {tick_size}.")
    return (price / tick_size).to_integral_value(rounding=ROUND_FLOOR) * tick_size


def ceil_to_tick(price: Decimal, tick_size: Decimal) -> Decimal:
    """Round ``price`` UP to the nearest multiple of ``tick_size``."""
    if not price.is_finite():
        raise ValueError(f"price must be finite, got {price}.")
    if not tick_size.is_finite() or tick_size <= Decimal("0"):
        raise ValueError(f"tick_size must be finite and > 0, got {tick_size}.")
    return (price / tick_size).to_integral_value(rounding=ROUND_CEILING) * tick_size


def compute_reservation_price(
    mid_price: Decimal,
    volatility: Decimal,
    inventory: int,
    config: MarketMakingConfig,
) -> Decimal:
    """Compute Avellaneda-Stoikov reservation price R = M - gamma * I * sigma^2 * T."""
    _validate_market_inputs(mid_price, volatility)
    inv_dec = Decimal(inventory)
    skew = config.risk_aversion * inv_dec * (volatility * volatility) * config.time_horizon
    return mid_price - skew


def compute_adaptive_half_spread(
    volatility: Decimal,
    config: MarketMakingConfig,
) -> tuple[Decimal, Decimal]:
    """Compute adaptive half-spread H = H0 + c * sigma * sqrt(dt).

    Returns:
        Tuple of ``(half_spread, volatility_spread_component)``.
    """
    if not volatility.is_finite() or volatility <= Decimal("0"):
        raise ValueError(f"volatility must be finite and > 0, got {volatility}.")
    vol_component = config.volatility_multiplier * volatility * config.dt.sqrt()
    half_spread = config.base_half_spread + vol_component
    return half_spread, vol_component


def _finalize_tick_quotes(
    raw_bid: Decimal,
    raw_ask: Decimal,
    tick_size: Decimal,
) -> tuple[Decimal, Decimal]:
    """Round bid DOWN and ask UP to tick_size while enforcing > 0 and bid < ask."""
    bid_price = max(tick_size, floor_to_tick(raw_bid, tick_size))
    ask_price = max(bid_price + tick_size, ceil_to_tick(raw_ask, tick_size))
    return bid_price, ask_price


def generate_adaptive_quote_pair(
    mid_price: Decimal,
    volatility: Decimal,
    inventory: int,
    config: MarketMakingConfig,
) -> tuple[QuotePair, Decimal, Decimal]:
    """Generate inventory- and volatility-aware bid/ask quotes.

    Returns:
        Tuple of ``(quote_pair, inventory_skew, volatility_spread_component)``.
    """
    _validate_market_inputs(mid_price, volatility)

    reservation_price = compute_reservation_price(mid_price, volatility, inventory, config)
    half_spread, vol_component = compute_adaptive_half_spread(volatility, config)

    raw_bid = reservation_price - half_spread
    raw_ask = reservation_price + half_spread
    bid_price, ask_price = _finalize_tick_quotes(raw_bid, raw_ask, config.tick_size)

    quote_pair = QuotePair(
        bid=Quote(side=OrderSide.BUY, price=bid_price, quantity=config.quote_size),
        ask=Quote(side=OrderSide.SELL, price=ask_price, quantity=config.quote_size),
        mid_price=mid_price,
        reservation_price=reservation_price,
        half_spread=half_spread,
        inventory=inventory,
        volatility=volatility,
    )
    inventory_skew = reservation_price - mid_price
    return quote_pair, inventory_skew, vol_component


def generate_fixed_baseline_quote_pair(
    mid_price: Decimal,
    volatility: Decimal,
    inventory: int,
    config: MarketMakingConfig,
) -> tuple[QuotePair, Decimal, Decimal]:
    """Generate fixed-spread symmetric quotes around mid-price (baseline strategy).

    Ignores inventory skew and volatility widening so later experiments can
    benchmark the adaptive strategy against a naive fixed-spread market maker.
    """
    _validate_market_inputs(mid_price, volatility)

    reservation_price = mid_price
    half_spread = config.base_half_spread
    raw_bid = mid_price - half_spread
    raw_ask = mid_price + half_spread
    bid_price, ask_price = _finalize_tick_quotes(raw_bid, raw_ask, config.tick_size)

    quote_pair = QuotePair(
        bid=Quote(side=OrderSide.BUY, price=bid_price, quantity=config.quote_size),
        ask=Quote(side=OrderSide.SELL, price=ask_price, quantity=config.quote_size),
        mid_price=mid_price,
        reservation_price=reservation_price,
        half_spread=half_spread,
        inventory=inventory,
        volatility=volatility,
    )
    return quote_pair, Decimal("0"), Decimal("0")

