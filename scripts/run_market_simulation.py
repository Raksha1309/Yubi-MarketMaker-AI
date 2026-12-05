"""CLI demonstration script for Stage 1 market simulation."""

from __future__ import annotations

import argparse
from collections import Counter

from marketmaker.logging_config import setup_logging
from marketmaker.market import (
    MarketRegime,
    MarketSimulationConfig,
    MarketSimulator,
    OrderSide,
)


def parse_args() -> argparse.Namespace:
    """Parse command-line options for running a sample market simulation."""
    parser = argparse.ArgumentParser(
        description="Run a reproducible simulated financial market (Stage 1 demo)."
    )
    parser.add_argument("--steps", type=int, default=1000, help="Number of simulation steps.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic NumPy random seed.")
    parser.add_argument("--initial-price", type=float, default=100.0, help="Starting mid-price.")
    parser.add_argument("--dt", type=float, default=1.0, help="Time increment per step.")
    parser.add_argument(
        "--initial-regime",
        type=str,
        default=MarketRegime.NORMAL.value,
        choices=[regime.value for regime in MarketRegime],
        help="Starting market regime.",
    )
    return parser.parse_args()


def main() -> None:
    """Execute the market simulation and print observed summary statistics."""
    args = parse_args()
    setup_logging(level="WARNING")

    config = MarketSimulationConfig(
        seed=args.seed,
        initial_price=args.initial_price,
        dt=args.dt,
        initial_regime=MarketRegime(args.initial_regime),
    )
    simulator = MarketSimulator(config)
    initial_price = simulator.state.mid_price

    events = simulator.run(num_steps=args.steps)
    prices = [initial_price] + [event.mid_price for event in events]
    all_orders = [order for event in events for order in event.orders]

    buy_orders = sum(1 for order in all_orders if order.side == OrderSide.BUY)
    sell_orders = sum(1 for order in all_orders if order.side == OrderSide.SELL)
    buy_volume = sum(order.quantity for order in all_orders if order.side == OrderSide.BUY)
    sell_volume = sum(order.quantity for order in all_orders if order.side == OrderSide.SELL)

    regime_counts = Counter(event.regime for event in events)
    total_steps = len(events)

    print("=== Yubi MarketMaker AI: Stage 1 Market Simulation Summary ===")
    print(f"Seed            : {config.seed}")
    print(f"Steps Executed  : {total_steps} (dt={config.dt})")
    print(f"Initial Price   : {initial_price:.4f}")
    print(f"Final Price     : {simulator.state.mid_price:.4f}")
    print(f"Min Price       : {min(prices):.4f}")
    print(f"Max Price       : {max(prices):.4f}")
    print(f"Buy Orders      : {buy_orders} (volume={buy_volume})")
    print(f"Sell Orders     : {sell_orders} (volume={sell_volume})")
    print("Regime Distribution:")
    for regime in MarketRegime:
        count = regime_counts.get(regime, 0)
        pct = (count / total_steps * 100.0) if total_steps > 0 else 0.0
        print(f"  - {regime.value:<16}: {count:>5} steps ({pct:5.1f}%)")


if __name__ == "__main__":
    main()

