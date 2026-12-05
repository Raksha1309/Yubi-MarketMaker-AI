"""Unit tests for the Stage 3 adaptive and baseline market-making strategies."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from marketmaker.market import MarketRegime, MarketSimulationConfig, MarketSimulator, MarketState, OrderSide
from marketmaker.orderbook import ExecutionEngine, OrderBook, OrderBookConfig, OrderType
from marketmaker.strategy import (
    FixedSpreadMarketMaker,
    MarketMaker,
    MarketMakingConfig,
    Quote,
    QuotePair,
    StrategyMode,
    to_execution_requests,
)

pytestmark = pytest.mark.unit


def _market_state(
    mid_price: float = 100.0,
    volatility: float = 0.20,
    regime: MarketRegime = MarketRegime.NORMAL,
    step: int = 1,
    timestamp: float = 1.0,
    drift: float = 0.0,
) -> MarketState:
    """Create a valid MarketState snapshot for strategy tests."""
    return MarketState(
        step=step,
        timestamp=timestamp,
        mid_price=mid_price,
        volatility=volatility,
        drift=drift,
        regime=regime,
    )


def test_quote_generation_exact_formulas_and_zero_inventory() -> None:
    """Verify exact Avellaneda-Stoikov reservation price, half-spread, and zero-inventory behavior."""
    config = MarketMakingConfig(
        tick_size=Decimal("0.01"),
        quote_size=15,
        base_half_spread=Decimal("0.10"),
        risk_aversion=Decimal("0.5"),
        time_horizon=Decimal("2.0"),
        dt=Decimal("1.0"),
        volatility_multiplier=Decimal("1.0"),
    )
    mm = MarketMaker(config)
    state = _market_state(mid_price=100.0, volatility=0.20)

    # Zero inventory: R == M, H = 0.10 + 1.0 * 0.20 * 1 = 0.30 -> bid=99.70, ask=100.30.
    decision_zero = mm.decide(state, inventory=0)
    qp0 = decision_zero.quote_pair
    assert qp0.reservation_price == Decimal("100.0")
    assert qp0.half_spread == Decimal("0.30")
    assert decision_zero.inventory_skew == Decimal("0")
    assert decision_zero.volatility_spread_component == Decimal("0.20")
    assert qp0.bid.price == Decimal("99.70")
    assert qp0.ask.price == Decimal("100.30")
    assert qp0.bid.quantity == 15
    assert qp0.ask.quantity == 15

    # Positive inventory (+10): R = 100.0 - 0.5 * 10 * (0.2^2) * 2.0 = 100.0 - 0.40 = 99.60.
    # Bid = 99.60 - 0.30 = 99.30, Ask = 99.60 + 0.30 = 99.90.
    decision_pos = mm.decide(state, inventory=10)
    qp_pos = decision_pos.quote_pair
    assert qp_pos.reservation_price == Decimal("99.600")
    assert decision_pos.inventory_skew == Decimal("-0.400")
    assert qp_pos.bid.price == Decimal("99.30")
    assert qp_pos.ask.price == Decimal("99.90")


def test_tick_alignment_rounds_bid_down_and_ask_up() -> None:
    """Bid must round DOWN and ask must round UP to exact multiples of tick_size."""
    config = MarketMakingConfig(
        tick_size=Decimal("0.05"),
        base_half_spread=Decimal("0.07"),
        risk_aversion=Decimal("0.10"),
        time_horizon=Decimal("1.0"),
        dt=Decimal("1.0"),
        volatility_multiplier=Decimal("0.0"),
    )
    mm = MarketMaker(config)
    state = _market_state(mid_price=100.03, volatility=0.50)

    # Zero inventory: raw_bid = 100.03 - 0.07 = 99.96 -> floor to 0.05 = 99.95
    # raw_ask = 100.03 + 0.07 = 100.10 -> ceil to 0.05 = 100.10
    qp = mm.generate_quotes(state, inventory=0)
    assert qp.bid.price == Decimal("99.95")
    assert qp.ask.price == Decimal("100.10")
    assert qp.bid.price % config.tick_size == Decimal("0")
    assert qp.ask.price % config.tick_size == Decimal("0")
    assert qp.bid.price < qp.ask.price


def test_positive_negative_and_monotonic_inventory_skew() -> None:
    """Positive inventory lowers quotes; negative inventory raises quotes monotonically."""
    config = MarketMakingConfig(
        tick_size=Decimal("0.01"),
        base_half_spread=Decimal("0.05"),
        risk_aversion=Decimal("0.25"),
        time_horizon=Decimal("1.0"),
        dt=Decimal("1.0"),
        volatility_multiplier=Decimal("0.5"),
    )
    mm = MarketMaker(config)
    state = _market_state(mid_price=100.0, volatility=0.40)

    inventories = [-500, -50, -10, 0, 10, 50, 500]
    quotes = [mm.generate_quotes(state, inventory=inv) for inv in inventories]

    # Positive inventory lowers reservation price below mid; negative raises above mid.
    assert quotes[1].reservation_price > quotes[3].reservation_price > quotes[5].reservation_price
    assert quotes[1].bid.price > quotes[3].bid.price > quotes[5].bid.price
    assert quotes[1].ask.price > quotes[3].ask.price > quotes[5].ask.price

    # Strictly monotonic reservation price across all signed inventories (no hard limit clipping).
    for prev, curr in zip(quotes, quotes[1:]):
        assert prev.reservation_price > curr.reservation_price


def test_volatility_adaptation_widens_and_narrows_half_spread() -> None:
    """Higher volatility widens half-spread; lower volatility reduces volatility component."""
    config = MarketMakingConfig(
        tick_size=Decimal("0.01"),
        base_half_spread=Decimal("0.05"),
        risk_aversion=Decimal("0.10"),
        time_horizon=Decimal("1.0"),
        dt=Decimal("1.0"),
        volatility_multiplier=Decimal("1.5"),
    )
    mm = MarketMaker(config)

    low_vol_state = _market_state(mid_price=100.0, volatility=0.10)
    high_vol_state = _market_state(mid_price=100.0, volatility=0.80)

    d_low = mm.decide(low_vol_state, inventory=0)
    d_high = mm.decide(high_vol_state, inventory=0)

    assert d_high.volatility_spread_component > d_low.volatility_spread_component
    assert d_high.quote_pair.half_spread > d_low.quote_pair.half_spread
    assert (d_high.quote_pair.ask.price - d_high.quote_pair.bid.price) > (
        d_low.quote_pair.ask.price - d_low.quote_pair.bid.price
    )
    # Exact mathematical check: H = 0.05 + 1.5 * sigma * sqrt(1)
    assert d_low.quote_pair.half_spread == Decimal("0.20")
    assert d_high.quote_pair.half_spread == Decimal("1.25")


def test_fixed_baseline_ignores_inventory_and_volatility() -> None:
    """Fixed-spread baseline quotes symmetrically at mid +/- H0 regardless of inventory/vol."""
    config = MarketMakingConfig(
        strategy_mode=StrategyMode.FIXED_BASELINE,
        tick_size=Decimal("0.01"),
        base_half_spread=Decimal("0.25"),
        quote_size=20,
    )
    baseline = FixedSpreadMarketMaker(config)

    d1 = baseline.decide(_market_state(mid_price=100.0, volatility=0.10), inventory=0)
    d2 = baseline.decide(_market_state(mid_price=100.0, volatility=2.50), inventory=250)

    assert d1.strategy_mode == StrategyMode.FIXED_BASELINE
    assert d1.quote_pair.bid.price == Decimal("99.75")
    assert d1.quote_pair.ask.price == Decimal("100.25")
    assert d1.quote_pair.reservation_price == Decimal("100.0")
    assert d1.inventory_skew == Decimal("0")
    assert d1.volatility_spread_component == Decimal("0")

    assert d2.quote_pair.bid.price == d1.quote_pair.bid.price
    assert d2.quote_pair.ask.price == d1.quote_pair.ask.price


def test_deterministic_outputs_and_market_regimes_with_simulator() -> None:
    """Same state+inventory always yields identical decisions across all simulated regimes."""
    mm = MarketMaker(MarketMakingConfig())
    sim = MarketSimulator(MarketSimulationConfig(seed=42))
    events = sim.run(num_steps=300)

    seen_regimes = set()
    for event in events:
        state = MarketState(
            step=event.step,
            timestamp=event.timestamp,
            mid_price=event.mid_price,
            volatility=event.volatility,
            drift=event.drift,
            regime=event.regime,
        )
        seen_regimes.add(state.regime)

        d_a = mm.decide(state, inventory=15)
        d_b = mm.decide(state, inventory=15)
        assert d_a == d_b
        assert d_a.quote_pair.bid.price > Decimal("0")
        assert d_a.quote_pair.ask.price > Decimal("0")
        assert d_a.quote_pair.bid.price < d_a.quote_pair.ask.price
        assert d_a.quote_pair.bid.price % mm.config.tick_size == Decimal("0")
        assert d_a.quote_pair.ask.price % mm.config.tick_size == Decimal("0")

    assert seen_regimes == {
        MarketRegime.NORMAL,
        MarketRegime.TRENDING,
        MarketRegime.HIGH_VOLATILITY,
    }


def test_extreme_valid_inputs_preserve_positivity_and_spread_ordering() -> None:
    """Even extreme inventories, tiny mid-prices, or huge volatility keep 0 < bid < ask."""
    config = MarketMakingConfig(
        tick_size=Decimal("0.01"),
        base_half_spread=Decimal("0.01"),
        risk_aversion=Decimal("1.0"),
        time_horizon=Decimal("5.0"),
        volatility_multiplier=Decimal("1.0"),
    )
    mm = MarketMaker(config)

    # Extreme long inventory pushes raw R - H deeply negative.
    tiny_long_state = _market_state(mid_price=0.02, volatility=2.0)
    qp_long = mm.generate_quotes(tiny_long_state, inventory=100_000)
    assert qp_long.bid.price >= config.tick_size
    assert qp_long.bid.price < qp_long.ask.price
    assert qp_long.bid.price % config.tick_size == Decimal("0")
    assert qp_long.ask.price % config.tick_size == Decimal("0")

    # Extreme short inventory pushes quotes strongly upward.
    qp_short = mm.generate_quotes(_market_state(mid_price=100.0, volatility=5.0), inventory=-100_000)
    assert qp_short.bid.price > Decimal("0")
    assert qp_short.bid.price < qp_short.ask.price


def test_invalid_configs_and_models_rejected() -> None:
    """Invalid strategy parameters and quote models raise ValidationError."""
    with pytest.raises(ValidationError):
        MarketMakingConfig(tick_size=Decimal("0"))
    with pytest.raises(ValidationError):
        MarketMakingConfig(tick_size=Decimal("-0.01"))
    with pytest.raises(ValidationError):
        MarketMakingConfig(quote_size=0)
    with pytest.raises(ValidationError):
        MarketMakingConfig(base_half_spread=Decimal("0"))
    with pytest.raises(ValidationError):
        MarketMakingConfig(risk_aversion=Decimal("0"))
    with pytest.raises(ValidationError):
        MarketMakingConfig(time_horizon=Decimal("-1.0"))
    with pytest.raises(ValidationError):
        MarketMakingConfig(dt=Decimal("0"))
    with pytest.raises(ValidationError):
        MarketMakingConfig(volatility_multiplier=Decimal("-0.5"))

    with pytest.raises(ValidationError):
        Quote(side=OrderSide.BUY, price=Decimal("0"), quantity=10)
    with pytest.raises(ValidationError):
        Quote(side=OrderSide.BUY, price=Decimal("100.00"), quantity=0)

    with pytest.raises(ValidationError):
        QuotePair(
            bid=Quote(side=OrderSide.BUY, price=Decimal("100.00"), quantity=10),
            ask=Quote(side=OrderSide.SELL, price=Decimal("100.00"), quantity=10),
            mid_price=Decimal("100.00"),
            reservation_price=Decimal("100.00"),
            half_spread=Decimal("0.05"),
            inventory=0,
            volatility=Decimal("0.20"),
        )


def test_execution_request_adapter_compatibility() -> None:
    """Execution adapter converts QuotePair into valid LIMIT ExecutionRequests accepted by ExecutionEngine."""
    mm = MarketMaker(MarketMakingConfig(tick_size=Decimal("0.01"), quote_size=10))
    state = _market_state(mid_price=100.0, volatility=0.20, timestamp=5.0)
    qp = mm.generate_quotes(state, inventory=0)

    bid_req, ask_req = to_execution_requests(
        quote_pair=qp,
        owner_id="mm_agent",
        bid_order_id="mm-bid-1",
        ask_order_id="mm-ask-1",
        timestamp=state.timestamp,
    )
    assert bid_req.order_type == OrderType.LIMIT
    assert ask_req.order_type == OrderType.LIMIT

    engine = ExecutionEngine(OrderBook(OrderBookConfig(tick_size=Decimal("0.01"))))
    res_bid = engine.execute_request(bid_req)
    res_ask = engine.execute_request(ask_req)

    assert res_bid.resting is True
    assert res_ask.resting is True
    assert engine.order_book.best_bid() == qp.bid.price
    assert engine.order_book.best_ask() == qp.ask.price

