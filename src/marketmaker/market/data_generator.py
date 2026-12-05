"""Stochastic price, regime-transition, and order-flow generators."""

from __future__ import annotations

import math

import numpy as np

from marketmaker.market.models import (
    MarketRegime,
    MarketSimulationConfig,
    OrderFlowEvent,
    OrderSide,
)

_ORDERED_REGIMES: tuple[MarketRegime, ...] = (
    MarketRegime.NORMAL,
    MarketRegime.TRENDING,
    MarketRegime.HIGH_VOLATILITY,
)


class MarketDataGenerator:
    """Reproducible NumPy-based generator for prices, regimes, and order flow.

    This component intentionally has zero visibility into any trading strategy,
    order book, or inventory state. All randomness comes exclusively from an
    explicit ``numpy.random.Generator`` instance.
    """

    def __init__(
        self,
        config: MarketSimulationConfig,
        rng: np.random.Generator | None = None,
    ) -> None:
        """Initialize the generator with validated settings and a seeded RNG.

        Args:
            config: Validated ``MarketSimulationConfig`` controlling price dynamics,
                regime transitions, and order-flow parameters.
            rng: Optional pre-seeded NumPy random generator. When omitted, a new
                generator is seeded from ``config.seed``.
        """
        self._config = config
        self._rng = rng if rng is not None else np.random.default_rng(config.seed)

    @property
    def config(self) -> MarketSimulationConfig:
        """Return the immutable generator configuration."""
        return self._config

    def next_regime(self, current_regime: MarketRegime) -> MarketRegime:
        """Sample the next market regime using the configured Markov matrix.

        Args:
            current_regime: Active regime before the transition step.

        Returns:
            The sampled ``MarketRegime`` for the upcoming step.
        """
        row = self._config.transition_matrix[current_regime]
        probabilities = np.array([row[regime] for regime in _ORDERED_REGIMES], dtype=np.float64)
        # Normalize defensively against tiny floating-point rounding drift.
        probabilities /= probabilities.sum()
        chosen_idx = int(self._rng.choice(len(_ORDERED_REGIMES), p=probabilities))
        return _ORDERED_REGIMES[chosen_idx]

    def next_price(self, current_price: float, regime: MarketRegime) -> float:
        """Advance mid-price by one step using discrete Brownian dynamics.

        Computes:
            P(t+1) = P(t) + mu * dt + sigma * sqrt(dt) * epsilon

        where ``epsilon ~ N(0, 1)`` is drawn from a standard normal distribution,
        and enforces ``P(t+1) >= config.min_price > 0`` to preserve strict
        price positivity.

        Args:
            current_price: Current mid-price P(t) > 0.
            regime: Active ``MarketRegime`` supplying drift (mu) and volatility (sigma).

        Returns:
            Strictly positive next mid-price P(t+1).
        """
        if current_price <= 0.0 or not math.isfinite(current_price):
            raise ValueError(f"current_price must be finite and positive, got {current_price}.")

        params = self._config.regime_params[regime]
        dt = self._config.dt
        epsilon = float(self._rng.standard_normal())

        raw_next_price = current_price + (params.drift * dt) + (params.volatility * math.sqrt(dt) * epsilon)
        return max(self._config.min_price, raw_next_price)

    def generate_order_flow(
        self,
        timestamp: float,
        regime: MarketRegime,
        starting_order_id: int = 1,
    ) -> tuple[OrderFlowEvent, ...]:
        """Generate synthetic incoming buy and sell market orders for one step.

        Order count follows a Poisson arrival process with rate
        ``arrival_rate * dt``. Each order's side is drawn independently via a
        Bernoulli trial with probability ``buy_probability``, and its quantity is
        drawn from a shifted Poisson distribution clamped to
        ``[min_order_quantity, max_order_quantity]``.

        Args:
            timestamp: Simulation timestamp associated with this step.
            regime: Active ``MarketRegime`` controlling arrival intensity and bias.
            starting_order_id: First sequential order identifier to assign.

        Returns:
            Tuple of validated ``OrderFlowEvent`` instances.
        """
        if timestamp < 0.0 or not math.isfinite(timestamp):
            raise ValueError(f"timestamp must be finite and non-negative, got {timestamp}.")
        if starting_order_id < 1:
            raise ValueError(f"starting_order_id must be >= 1, got {starting_order_id}.")

        params = self._config.regime_params[regime]
        expected_arrivals = params.arrival_rate * self._config.dt
        num_orders = int(self._rng.poisson(expected_arrivals)) if expected_arrivals > 0.0 else 0

        if num_orders == 0:
            return ()

        buy_draws = self._rng.random(num_orders) < params.buy_probability
        poisson_mean = max(params.mean_order_size - 1.0, 0.0)
        raw_quantities = 1 + self._rng.poisson(poisson_mean, size=num_orders)
        clamped_quantities = np.clip(
            raw_quantities,
            self._config.min_order_quantity,
            self._config.max_order_quantity,
        )

        orders: list[OrderFlowEvent] = []
        for idx in range(num_orders):
            side = OrderSide.BUY if bool(buy_draws[idx]) else OrderSide.SELL
            orders.append(
                OrderFlowEvent(
                    order_id=starting_order_id + idx,
                    timestamp=timestamp,
                    side=side,
                    quantity=int(clamped_quantities[idx]),
                    regime=regime,
                )
            )

        return tuple(orders)

