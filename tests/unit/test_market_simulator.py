"""Unit tests for the Stage 1 market simulation module."""

from __future__ import annotations

import numpy as np
import pytest
from pydantic import ValidationError

from marketmaker.market import (
    MarketEvent,
    MarketRegime,
    MarketSimulationConfig,
    MarketSimulator,
    MarketState,
    OrderFlowEvent,
    OrderSide,
    RegimeParameters,
    default_regime_params,
    default_transition_matrix,
)

pytestmark = pytest.mark.unit


def _absorbing_transition_matrix(regime: MarketRegime) -> dict[MarketRegime, dict[MarketRegime, float]]:
    """Return a transition matrix that always stays in or moves to ``regime``."""
    return {
        src: {dst: (1.0 if dst == regime else 0.0) for dst in MarketRegime}
        for src in MarketRegime
    }


def test_initial_state_matches_config() -> None:
    """Simulator starts at step 0, timestamp 0.0, and configured initial price."""
    config = MarketSimulationConfig(
        seed=123,
        initial_price=250.5,
        initial_regime=MarketRegime.TRENDING,
    )
    sim = MarketSimulator(config)

    assert sim.state.step == 0
    assert sim.state.timestamp == 0.0
    assert sim.state.mid_price == pytest.approx(250.5)
    assert sim.state.regime == MarketRegime.TRENDING
    assert sim.state.volatility == pytest.approx(config.regime_params[MarketRegime.TRENDING].volatility)


def test_prices_stay_strictly_positive_even_under_severe_downward_stress() -> None:
    """Mid-price must remain strictly positive even under extreme negative drift/volatility."""
    params = default_regime_params()
    params[MarketRegime.HIGH_VOLATILITY] = RegimeParameters(
        drift=-2.5,
        volatility=5.0,
        arrival_rate=2.0,
        buy_probability=0.5,
        mean_order_size=5.0,
    )
    config = MarketSimulationConfig(
        seed=7,
        initial_price=5.0,
        min_price=0.05,
        initial_regime=MarketRegime.HIGH_VOLATILITY,
        regime_params=params,
        transition_matrix=_absorbing_transition_matrix(MarketRegime.HIGH_VOLATILITY),
    )
    sim = MarketSimulator(config)
    events = sim.run(num_steps=300)

    assert all(event.mid_price > 0.0 for event in events)
    assert all(event.mid_price >= config.min_price for event in events)


def test_reproducibility_with_same_seed() -> None:
    """Two simulators with identical config and seed produce identical event streams."""
    config = MarketSimulationConfig(seed=99, initial_price=100.0, dt=0.5)
    events_a = MarketSimulator(config).run(num_steps=150)
    events_b = MarketSimulator(config).run(num_steps=150)

    assert events_a == events_b


def test_different_seeds_produce_different_trajectories() -> None:
    """Different seeds produce distinct simulated price paths."""
    events_a = MarketSimulator(MarketSimulationConfig(seed=10)).run(num_steps=100)
    events_b = MarketSimulator(MarketSimulationConfig(seed=11)).run(num_steps=100)

    prices_a = [e.mid_price for e in events_a]
    prices_b = [e.mid_price for e in events_b]
    assert prices_a != prices_b


def test_monotonic_timestamps() -> None:
    """Timestamps increase strictly by dt at every step and match contained orders."""
    dt = 0.25
    sim = MarketSimulator(MarketSimulationConfig(seed=42, dt=dt))
    events = sim.run(num_steps=120)

    prev_ts = 0.0
    for idx, event in enumerate(events, start=1):
        assert event.step == idx
        assert event.timestamp > prev_ts
        assert event.timestamp == pytest.approx(idx * dt)
        for order in event.orders:
            assert order.timestamp == pytest.approx(event.timestamp)
        prev_ts = event.timestamp


def test_positive_order_quantities_and_both_sides_generated() -> None:
    """All generated incoming market orders have positive quantities within bounds."""
    config = MarketSimulationConfig(
        seed=42,
        min_order_quantity=2,
        max_order_quantity=40,
    )
    events = MarketSimulator(config).run(num_steps=200)
    all_orders = [order for event in events for order in event.orders]

    assert len(all_orders) > 0
    assert all(order.quantity > 0 for order in all_orders)
    assert all(2 <= order.quantity <= 40 for order in all_orders)
    sides = {order.side for order in all_orders}
    assert sides == {OrderSide.BUY, OrderSide.SELL}


def test_all_three_regimes_behave_distinctly_and_transition() -> None:
    """Verify NORMAL, TRENDING, and HIGH_VOLATILITY regimes and Markov transitions."""
    # 1. Multi-regime run visits all three regimes.
    multi_events = MarketSimulator(MarketSimulationConfig(seed=42)).run(num_steps=1000)
    observed_regimes = {event.regime for event in multi_events}
    assert observed_regimes == {
        MarketRegime.NORMAL,
        MarketRegime.TRENDING,
        MarketRegime.HIGH_VOLATILITY,
    }

    # 2. Stationary HIGH_VOLATILITY exhibits higher return std than stationary NORMAL.
    normal_cfg = MarketSimulationConfig(
        seed=42,
        initial_regime=MarketRegime.NORMAL,
        transition_matrix=_absorbing_transition_matrix(MarketRegime.NORMAL),
    )
    hv_cfg = MarketSimulationConfig(
        seed=42,
        initial_regime=MarketRegime.HIGH_VOLATILITY,
        transition_matrix=_absorbing_transition_matrix(MarketRegime.HIGH_VOLATILITY),
    )
    normal_changes = [e.price_change for e in MarketSimulator(normal_cfg).run(num_steps=400)]
    hv_changes = [e.price_change for e in MarketSimulator(hv_cfg).run(num_steps=400)]
    assert float(np.std(hv_changes)) > float(np.std(normal_changes))

    # 3. Stationary TRENDING with strong positive drift moves upward on average.
    params = default_regime_params()
    params[MarketRegime.TRENDING] = RegimeParameters(drift=0.5, volatility=0.1)
    trend_cfg = MarketSimulationConfig(
        seed=42,
        initial_regime=MarketRegime.TRENDING,
        regime_params=params,
        transition_matrix=_absorbing_transition_matrix(MarketRegime.TRENDING),
    )
    trend_events = MarketSimulator(trend_cfg).run(num_steps=200)
    assert trend_events[-1].mid_price > trend_cfg.initial_price


def test_requested_simulation_lengths_by_steps_and_duration() -> None:
    """Simulator returns exact event count for num_steps and duration_seconds."""
    sim_steps = MarketSimulator(MarketSimulationConfig(seed=1, dt=0.5))
    events_steps = sim_steps.run(num_steps=37)
    assert len(events_steps) == 37

    sim_duration = MarketSimulator(MarketSimulationConfig(seed=1, dt=0.5))
    events_duration = sim_duration.run(duration_seconds=12.5)
    assert len(events_duration) == 25
    assert events_duration[-1].timestamp == pytest.approx(12.5)


def test_invalid_configurations_and_models_raise_errors() -> None:
    """Invalid prices, volatilities, probabilities, quantities, and run args are rejected."""
    with pytest.raises(ValidationError):
        MarketSimulationConfig(initial_price=0.0)

    with pytest.raises(ValidationError):
        MarketSimulationConfig(initial_price=-10.0)

    with pytest.raises(ValidationError):
        MarketSimulationConfig(min_price=150.0, initial_price=100.0)

    with pytest.raises(ValidationError):
        MarketSimulationConfig(dt=0.0)

    with pytest.raises(ValidationError):
        RegimeParameters(drift=0.0, volatility=-0.1)

    with pytest.raises(ValidationError):
        RegimeParameters(drift=0.0, volatility=0.1, buy_probability=1.2)

    with pytest.raises(ValidationError):
        MarketSimulationConfig(min_order_quantity=10, max_order_quantity=5)

    bad_matrix = default_transition_matrix()
    bad_matrix[MarketRegime.NORMAL][MarketRegime.NORMAL] = 0.5  # Row no longer sums to 1.0
    with pytest.raises(ValidationError):
        MarketSimulationConfig(transition_matrix=bad_matrix)

    incomplete_params = default_regime_params()
    del incomplete_params[MarketRegime.TRENDING]
    with pytest.raises(ValidationError):
        MarketSimulationConfig(regime_params=incomplete_params)

    with pytest.raises(ValidationError):
        OrderFlowEvent(
            order_id=1,
            timestamp=1.0,
            side=OrderSide.BUY,
            quantity=0,
            regime=MarketRegime.NORMAL,
        )

    with pytest.raises(ValidationError):
        MarketState(
            step=0,
            timestamp=-1.0,
            mid_price=100.0,
            volatility=0.1,
            drift=0.0,
            regime=MarketRegime.NORMAL,
        )

    with pytest.raises(ValidationError):
        MarketEvent(
            step=1,
            timestamp=1.0,
            previous_mid_price=100.0,
            mid_price=101.0,
            price_change=1.0,
            volatility=0.1,
            drift=0.0,
            regime=MarketRegime.NORMAL,
            orders=(
                OrderFlowEvent(
                    order_id=1,
                    timestamp=2.0,
                    side=OrderSide.BUY,
                    quantity=5,
                    regime=MarketRegime.NORMAL,
                ),
            ),
        )

    sim = MarketSimulator()
    with pytest.raises(ValueError):
        sim.run()
    with pytest.raises(ValueError):
        sim.run(num_steps=10, duration_seconds=10.0)
    with pytest.raises(ValueError):
        sim.run(num_steps=0)
    with pytest.raises(ValueError):
        sim.run(duration_seconds=0.0)
    with pytest.raises(ValueError):
        sim.run(duration_seconds=0.5)  # Smaller than default dt=1.0

