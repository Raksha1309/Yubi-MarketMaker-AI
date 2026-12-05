"""Typed, Pydantic-validated models for market-making quoting strategies."""

from __future__ import annotations

from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from marketmaker.market.models import MarketRegime, OrderSide


class StrategyMode(str, Enum):
    """Supported market-making quoting strategy modes."""

    ADAPTIVE = "ADAPTIVE"
    FIXED_BASELINE = "FIXED_BASELINE"


class MarketMakingConfig(BaseModel):
    """Validated configuration for adaptive and baseline market-making strategies."""

    model_config = ConfigDict(frozen=True)

    strategy_mode: StrategyMode = Field(
        default=StrategyMode.ADAPTIVE,
        description="Quoting mode: ADAPTIVE (inventory/vol-aware) or FIXED_BASELINE.",
    )
    tick_size: Decimal = Field(
        default=Decimal("0.01"),
        gt=Decimal("0"),
        description="Instrument tick size (> 0) used for bid floor / ask ceiling rounding.",
    )
    quote_size: int = Field(
        default=10,
        gt=0,
        description="Order quantity (> 0) quoted on each side.",
    )
    base_half_spread: Decimal = Field(
        default=Decimal("0.05"),
        gt=Decimal("0"),
        description="Baseline half-spread H0 (> 0) in price units.",
    )
    risk_aversion: Decimal = Field(
        default=Decimal("0.10"),
        gt=Decimal("0"),
        description="Inventory risk aversion coefficient gamma (> 0) in R = M - gamma*I*sigma^2*T.",
    )
    time_horizon: Decimal = Field(
        default=Decimal("1.0"),
        gt=Decimal("0"),
        description="Effective inventory horizon T (> 0) in reservation price formula.",
    )
    dt: Decimal = Field(
        default=Decimal("1.0"),
        gt=Decimal("0"),
        description="Step time increment dt (> 0) used in volatility spread scaling.",
    )
    volatility_multiplier: Decimal = Field(
        default=Decimal("0.50"),
        ge=Decimal("0"),
        description="Volatility sensitivity coefficient c (>= 0) in H = H0 + c*sigma*sqrt(dt).",
    )

    @field_validator(
        "tick_size",
        "base_half_spread",
        "risk_aversion",
        "time_horizon",
        "dt",
        "volatility_multiplier",
    )
    @classmethod
    def validate_finite_decimals(cls, value: Decimal) -> Decimal:
        """Ensure all Decimal parameters are finite (not NaN or Infinity)."""
        if not value.is_finite():
            raise ValueError(f"Decimal parameter must be finite, got {value}.")
        return value


class Quote(BaseModel):
    """Single side of a proposed market-making quote."""

    model_config = ConfigDict(frozen=True)

    side: OrderSide = Field(..., description="Quote side (BUY for bid, SELL for ask).")
    price: Decimal = Field(..., gt=Decimal("0"), description="Strictly positive tick-aligned quote price.")
    quantity: int = Field(..., gt=0, description="Strictly positive quote quantity.")

    @field_validator("price")
    @classmethod
    def validate_finite_positive_price(cls, value: Decimal) -> Decimal:
        """Reject non-finite or non-positive quote prices."""
        if not value.is_finite() or value <= Decimal("0"):
            raise ValueError(f"Quote price must be finite and > 0, got {value}.")
        return value


class QuotePair(BaseModel):
    """Two-sided bid/ask quote pair with diagnostic pricing components."""

    model_config = ConfigDict(frozen=True)

    bid: Quote = Field(..., description="Bid (BUY) quote.")
    ask: Quote = Field(..., description="Ask (SELL) quote.")
    mid_price: Decimal = Field(..., gt=Decimal("0"), description="Observed market mid-price M.")
    reservation_price: Decimal = Field(..., description="Computed reservation price R.")
    half_spread: Decimal = Field(..., gt=Decimal("0"), description="Computed half-spread H.")
    inventory: int = Field(..., description="Signed inventory I used for quote calculation.")
    volatility: Decimal = Field(..., gt=Decimal("0"), description="Market volatility sigma used.")

    @field_validator("mid_price", "reservation_price", "half_spread", "volatility")
    @classmethod
    def validate_finite_quote_decimals(cls, value: Decimal) -> Decimal:
        """Ensure all Decimal diagnostic fields are finite."""
        if not value.is_finite():
            raise ValueError(f"QuotePair Decimal field must be finite, got {value}.")
        return value

    @model_validator(mode="after")
    def validate_quote_pair_invariants(self) -> QuotePair:
        """Enforce bid=BUY, ask=SELL, positive prices, and strict bid < ask."""
        if self.bid.side != OrderSide.BUY:
            raise ValueError(f"bid quote must have side=BUY, got {self.bid.side.value}.")
        if self.ask.side != OrderSide.SELL:
            raise ValueError(f"ask quote must have side=SELL, got {self.ask.side.value}.")
        if self.bid.price >= self.ask.price:
            raise ValueError(
                f"QuotePair must satisfy bid.price < ask.price (got bid={self.bid.price}, ask={self.ask.price})."
            )
        return self


class StrategyDecision(BaseModel):
    """Full deterministic decision artifact produced for a market state and inventory."""

    model_config = ConfigDict(frozen=True)

    strategy_mode: StrategyMode
    quote_pair: QuotePair
    step: int = Field(..., ge=0)
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False)
    regime: MarketRegime
    inventory_skew: Decimal = Field(
        ...,
        description="Reservation price shift (R - M); negative when long, positive when short.",
    )
    volatility_spread_component: Decimal = Field(
        ...,
        ge=Decimal("0"),
        description="Adaptive spread widening term c * sigma * sqrt(dt).",
    )

    @field_validator("inventory_skew", "volatility_spread_component")
    @classmethod
    def validate_finite_components(cls, value: Decimal) -> Decimal:
        """Ensure diagnostic decision terms are finite."""
        if not value.is_finite():
            raise ValueError(f"Decision component must be finite, got {value}.")
        return value

