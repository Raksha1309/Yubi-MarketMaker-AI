"""Shared pytest fixtures for Yubi MarketMaker AI unit and invariant tests."""

from __future__ import annotations

import numpy as np
import pytest

from marketmaker.config import AppConfig, load_config


@pytest.fixture()
def default_config() -> AppConfig:
    """Return a validated AppConfig loaded from config/default.yaml."""
    return load_config()


@pytest.fixture()
def deterministic_rng() -> np.random.Generator:
    """Return a seeded NumPy Generator for reproducible tests."""
    return np.random.default_rng(seed=42)

