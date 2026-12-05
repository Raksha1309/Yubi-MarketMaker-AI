"""Typed, validated data models for the simulated financial market."""

from __future__ import annotations

import math
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MarketRegime(str, Enum):
    """Supported macroeconomic / microstructure market regimes."""

    NORMAL = "NORMAL"
    TRENDING = "TRENDING"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"


class OrderSide(str, Enum):
    """Side of an incoming market order."""

    BUY = "BUY"
    SELL = "SELL"


class RegimeParameters(BaseModel):
    """Stochastic drift, volatility, and order-flow parameters for a single regime."""

    model_config = ConfigDict(frozen=True)

    drift: float = Field(
        ...,
        allow_inf_nan=False,
        description="Per-unit-time drift (mu) in P(t+1) = P(t) + mu*dt + sigma*sqrt(dt)*eps.",
    )
    volatility: float = Field(
        ...,
        gt=0.0,
        allow_inf_nan=False,
        description="Per-sqrt(time) volatility (sigma > 0).",
    )
    arrival_rate: float = Field(
        default=3.0,
        ge=0.0,
        allow_inf_nan=False,
        description="Expected Poisson arrival rate of incoming market orders per unit time.",
    )
    buy_probability: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        allow_inf_nan=False,
        description="Probability that an incoming market order is a BUY order.",
    )
    mean_order_size: float = Field(
        default=10.0,
        gt=0.0,
        allow_inf_nan=False,
        description="Expected quantity of each incoming market order.",
    )


def default_regime_params() -> dict[MarketRegime, RegimeParameters]:
    """Return sensible default parameters for all three market regimes."""
    return {
        MarketRegime.NORMAL: RegimeParameters(
            drift=0.0,
            volatility=0.15,
            arrival_rate=3.0,
            buy_probability=0.50,
            mean_order_size=8.0,
        ),
        MarketRegime.TRENDING: RegimeParameters(
            drift=0.06,
            volatility=0.20,
            arrival_rate=4.0,
            buy_probability=0.60,
            mean_order_size=10.0,
        ),
        MarketRegime.HIGH_VOLATILITY: RegimeParameters(
            drift=0.0,
            volatility=0.60,
            arrival_rate=6.0,
            buy_probability=0.50,
            mean_order_size=15.0,
        ),
    }


def default_transition_matrix() -> dict[MarketRegime, dict[MarketRegime, float]]:
    """Return a default Markov regime transition probability matrix."""
    return {
        MarketRegime.NORMAL: {
            MarketRegime.NORMAL: 0.94,
            MarketRegime.TRENDING: 0.04,
            MarketRegime.HIGH_VOLATILITY: 0.02,
        },
        MarketRegime.TRENDING: {
            MarketRegime.NORMAL: 0.08,
            MarketRegime.TRENDING: 0.88,
            MarketRegime.HIGH_VOLATILITY: 0.04,
        },
        MarketRegime.HIGH_VOLATILITY: {
            MarketRegime.NORMAL: 0.10,
            MarketRegime.TRENDING: 0.05,
            MarketRegime.HIGH_VOLATILITY: 0.85,
        },
    }


class MarketSimulationConfig(BaseModel):
    """Validated configuration for the market data generator and simulator."""

    model_config = ConfigDict(frozen=True)

    seed: int = Field(default=42, ge=0, description="Deterministic RNG seed.")
    initial_price: float = Field(
        default=100.0,
        gt=0.0,
        allow_inf_nan=False,
        description="Initial mid-price P(0) > 0.",
    )
    min_price: float = Field(
        default=0.01,
        gt=0.0,
        allow_inf_nan=False,
        description="Strict positive floor applied to simulated prices.",
    )
    dt: float = Field(
        default=1.0,
        gt=0.0,
        allow_inf_nan=False,
        description="Time increment per simulation step.",
    )
    initial_regime: MarketRegime = Field(
        default=MarketRegime.NORMAL,
        description="Starting market regime at step 0.",
    )
    min_order_quantity: int = Field(
        default=1,
        gt=0,
        description="Minimum quantity for a generated market order.",
    )
    max_order_quantity: int = Field(
        default=100,
        gt=0,
        description="Maximum quantity for a generated market order.",
    )
    regime_params: dict[MarketRegime, RegimeParameters] = Field(
        default_factory=default_regime_params,
        description="Drift, volatility, and order-flow settings per regime.",
    )
    transition_matrix: dict[MarketRegime, dict[MarketRegime, float]] = Field(
        default_factory=default_transition_matrix,
        description="Row-stochastic Markov transition probabilities between regimes.",
    )

    @model_validator(mode="after")
    def validate_simulation_config(self) -> MarketSimulationConfig:
        """Validate price floor, quantity bounds, regime coverage, and transition rows."""
        if self.min_price > self.initial_price:
            raise ValueError("min_price cannot exceed initial_price.")

        if self.min_order_quantity > self.max_order_quantity:
            raise ValueError("min_order_quantity cannot exceed max_order_quantity.")

        expected_regimes = set(MarketRegime)
        if set(self.regime_params.keys()) != expected_regimes:
            raise ValueError(
                f"regime_params must define all regimes: {[r.value for r in MarketRegime]}"
            )

        if set(self.transition_matrix.keys()) != expected_regimes:
            raise ValueError(
                f"transition_matrix must define all source regimes: {[r.value for r in MarketRegime]}"
            )

        for src_regime, row in self.transition_matrix.items():
            if set(row.keys()) != expected_regimes:
                raise ValueError(
                    f"Transition row for {src_regime.value} must define all target regimes."
                )
            for dst_regime, prob in row.items():
                if not math.isfinite(prob) or prob < 0.0 or prob > 1.0:
                    raise ValueError(
                        f"Invalid transition probability ({src_regime.value} -> {dst_regime.value}): {prob}"
                    )
            row_sum = sum(row.values())
            if not math.isclose(row_sum, 1.0, abs_tol=1e-6):
                raise ValueError(
                    f"Transition probabilities for {src_regime.value} must sum to 1.0 (got {row_sum})."
                )

        return self


class OrderFlowEvent(BaseModel):
    """Single synthetic incoming market order independent of agent strategy."""

    model_config = ConfigDict(frozen=True)

    order_id: int = Field(..., ge=1, description="Monotonic synthetic order identifier.")
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False, description="Order arrival timestamp.")
    side: OrderSide = Field(..., description="Order direction (BUY or SELL).")
    quantity: int = Field(..., gt=0, description="Strictly positive order quantity.")
    regime: MarketRegime = Field(..., description="Active market regime at order arrival.")


class MarketState(BaseModel):
    """Immutable snapshot of the simulated market state at a point in time."""

    model_config = ConfigDict(frozen=True)

    step: int = Field(..., ge=0, description="Discrete simulation step index.")
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False, description="Simulated elapsed time.")
    mid_price: float = Field(..., gt=0.0, allow_inf_nan=False, description="Current fair mid-price.")
    volatility: float = Field(..., gt=0.0, allow_inf_nan=False, description="Active regime volatility.")
    drift: float = Field(..., allow_inf_nan=False, description="Active regime drift.")
    regime: MarketRegime = Field(..., description="Active market regime.")


class MarketEvent(BaseModel):
    """Structured event emitted after advancing the market simulator by one step."""

    model_config = ConfigDict(frozen=True)

    step: int = Field(..., ge=1, description="1-based step index of this event.")
    timestamp: float = Field(..., gt=0.0, allow_inf_nan=False, description="Event timestamp.")
    previous_mid_price: float = Field(..., gt=0.0, allow_inf_nan=False, description="Mid-price before step.")
    mid_price: float = Field(..., gt=0.0, allow_inf_nan=False, description="Mid-price after step.")
    price_change: float = Field(..., allow_inf_nan=False, description="Delta mid_price - previous_mid_price.")
    volatility: float = Field(..., gt=0.0, allow_inf_nan=False, description="Active volatility for this step.")
    drift: float = Field(..., allow_inf_nan=False, description="Active drift for this step.")
    regime: MarketRegime = Field(..., description="Active regime for this step.")
    orders: tuple[OrderFlowEvent, ...] = Field(
        default_factory=tuple,
        description="Incoming market orders generated during this step.",
    )

    @model_validator(mode="after")
    def validate_orders_match_event(self) -> MarketEvent:
        """Ensure all contained order flow events align with the step timestamp."""
        for order in self.orders:
            if not math.isclose(order.timestamp, self.timestamp, abs_tol=1e-9):
                raise ValueError(
                    f"Order {order.order_id} timestamp ({order.timestamp}) "
                    f"does not match MarketEvent timestamp ({self.timestamp})."
                )
        return self

