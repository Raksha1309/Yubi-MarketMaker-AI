"""Discrete-time market simulator orchestrating state, regimes, and order flow."""

from __future__ import annotations

import math

import numpy as np

from marketmaker.logging_config import get_logger
from marketmaker.market.data_generator import MarketDataGenerator
from marketmaker.market.models import (
    MarketEvent,
    MarketSimulationConfig,
    MarketState,
)

logger = get_logger("market.simulator")


class MarketSimulator:
    """Simulated financial market engine independent of any trading strategy.

    Maintains isolated simulation state, advances time in fixed increments ``dt``,
    transitions market regimes, updates mid-prices, and emits incoming market
    order flow.
    """

    def __init__(self, config: MarketSimulationConfig | None = None) -> None:
        """Initialize a new market simulator instance.

        Args:
            config: Validated ``MarketSimulationConfig``. Uses default settings if omitted.
        """
        self._config = config or MarketSimulationConfig()
        self._rng = np.random.default_rng(self._config.seed)
        self._generator = MarketDataGenerator(self._config, rng=self._rng)
        self._next_order_id = 1
        self._state = self._build_initial_state()
        logger.debug(
            "Initialized MarketSimulator(seed=%d, initial_price=%.4f, dt=%.4f, regime=%s)",
            self._config.seed,
            self._state.mid_price,
            self._config.dt,
            self._state.regime.value,
        )

    @property
    def config(self) -> MarketSimulationConfig:
        """Return the active simulator configuration."""
        return self._config

    @property
    def state(self) -> MarketState:
        """Return the current immutable ``MarketState`` snapshot."""
        return self._state

    def _build_initial_state(self) -> MarketState:
        """Construct the step-0 market state from configuration."""
        initial_params = self._config.regime_params[self._config.initial_regime]
        return MarketState(
            step=0,
            timestamp=0.0,
            mid_price=self._config.initial_price,
            volatility=initial_params.volatility,
            drift=initial_params.drift,
            regime=self._config.initial_regime,
        )

    def reset(self, seed: int | None = None) -> MarketState:
        """Reset simulator state and RNG back to step 0.

        Args:
            seed: Optional new non-negative random seed to apply on reset.

        Returns:
            The fresh step-0 ``MarketState``.
        """
        if seed is not None:
            self._config = self._config.model_copy(update={"seed": seed})
            # Re-validate via model_validate to enforce seed >= 0.
            self._config = MarketSimulationConfig.model_validate(self._config.model_dump())

        self._rng = np.random.default_rng(self._config.seed)
        self._generator = MarketDataGenerator(self._config, rng=self._rng)
        self._next_order_id = 1
        self._state = self._build_initial_state()
        return self._state

    def step(self) -> MarketEvent:
        """Advance the simulation by one discrete time step ``dt``.

        Returns:
            A structured ``MarketEvent`` containing the updated price, regime,
            timestamp, and generated incoming market orders.
        """
        next_step = self._state.step + 1
        next_timestamp = round(next_step * self._config.dt, 10)
        next_regime = self._generator.next_regime(self._state.regime)
        regime_params = self._config.regime_params[next_regime]

        previous_price = self._state.mid_price
        next_price = self._generator.next_price(previous_price, next_regime)

        orders = self._generator.generate_order_flow(
            timestamp=next_timestamp,
            regime=next_regime,
            starting_order_id=self._next_order_id,
        )
        self._next_order_id += len(orders)

        self._state = MarketState(
            step=next_step,
            timestamp=next_timestamp,
            mid_price=next_price,
            volatility=regime_params.volatility,
            drift=regime_params.drift,
            regime=next_regime,
        )

        event = MarketEvent(
            step=next_step,
            timestamp=next_timestamp,
            previous_mid_price=previous_price,
            mid_price=next_price,
            price_change=next_price - previous_price,
            volatility=regime_params.volatility,
            drift=regime_params.drift,
            regime=next_regime,
            orders=orders,
        )
        logger.debug(
            "Step %d | t=%.2f | regime=%s | mid=%.4f | orders=%d",
            event.step,
            event.timestamp,
            event.regime.value,
            event.mid_price,
            len(event.orders),
        )
        return event

    def run(
        self,
        num_steps: int | None = None,
        duration_seconds: float | None = None,
    ) -> list[MarketEvent]:
        """Run the simulator for a fixed step count or total simulated duration.

        Exactly one of ``num_steps`` or ``duration_seconds`` must be provided.

        Args:
            num_steps: Number of discrete simulation steps to execute (> 0).
            duration_seconds: Simulated duration in time units (> 0), converted
                to ``floor((duration_seconds + 1e-9) / dt)`` steps.

        Returns:
            Ordered list of ``MarketEvent`` objects emitted across the run.
        """
        if num_steps is not None and duration_seconds is not None:
            raise ValueError("Provide either num_steps or duration_seconds, not both.")
        if num_steps is None and duration_seconds is None:
            raise ValueError("Must provide either num_steps or duration_seconds.")

        if num_steps is not None:
            if num_steps <= 0:
                raise ValueError(f"num_steps must be positive, got {num_steps}.")
            total_steps = num_steps
        else:
            assert duration_seconds is not None
            if not math.isfinite(duration_seconds) or duration_seconds <= 0.0:
                raise ValueError(f"duration_seconds must be finite and positive, got {duration_seconds}.")
            total_steps = math.floor((duration_seconds + 1e-9) / self._config.dt)
            if total_steps <= 0:
                raise ValueError(
                    f"duration_seconds ({duration_seconds}) is smaller than dt ({self._config.dt})."
                )

        logger.info(
            "Running MarketSimulator for %d steps (seed=%d, initial_price=%.4f)",
            total_steps,
            self._config.seed,
            self._state.mid_price,
        )
        events = [self.step() for _ in range(total_steps)]
        logger.info(
            "Completed %d steps | final_price=%.4f | final_regime=%s",
            len(events),
            self._state.mid_price,
            self._state.regime.value,
        )
        return events

