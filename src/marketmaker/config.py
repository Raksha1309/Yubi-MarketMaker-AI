"""Foundational configuration schemas and loader for Yubi MarketMaker AI."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "default.yaml"

MarketRegime = Literal["normal", "volatile", "trending", "adversarial", "flash_crash"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class SimulationConfig(BaseModel):
    """Parameters governing the simulated market timeline and instrument grid."""

    seed: int = Field(default=42, ge=0, description="Deterministic RNG seed.")
    num_steps: int = Field(default=2000, gt=0, description="Total discrete simulation steps.")
    dt_seconds: float = Field(default=1.0, gt=0.0, description="Simulated time per step in seconds.")
    initial_mid_price: float = Field(default=100.0, gt=0.0, description="Starting fair mid price.")
    tick_size: float = Field(default=0.01, gt=0.0, description="Minimum price increment.")
    lot_size: int = Field(default=1, gt=0, description="Minimum order quantity increment.")
    regime: MarketRegime = Field(default="normal", description="Initial market regime.")


class MarketMicrostructureConfig(BaseModel):
    """Parameters describing synthetic price dynamics and participant mix."""

    base_volatility: float = Field(default=0.002, gt=0.0, description="Per-step return volatility.")
    jump_intensity: float = Field(default=0.02, ge=0.0, le=1.0, description="Probability of price jump per step.")
    jump_std: float = Field(default=0.015, ge=0.0, description="Standard deviation of jump returns.")
    noise_trader_rate: float = Field(default=0.65, ge=0.0, le=1.0, description="Arrival rate of uninformed orders.")
    informed_trader_rate: float = Field(default=0.15, ge=0.0, le=1.0, description="Arrival rate of informed orders.")
    adverse_flow_intensity: float = Field(default=0.20, ge=0.0, le=1.0, description="Strength of adversarial flow.")


class StrategyConfig(BaseModel):
    """Adjustable quoting parameters for the market-making strategy."""

    base_half_spread_bps: float = Field(default=10.0, gt=0.0, description="Baseline half-spread in basis points.")
    min_half_spread_bps: float = Field(default=2.0, gt=0.0, description="Minimum allowed half-spread in bps.")
    max_half_spread_bps: float = Field(default=150.0, gt=0.0, description="Maximum allowed half-spread in bps.")
    quote_size: int = Field(default=10, gt=0, description="Default order size per quoted level.")
    inventory_skew_factor: float = Field(default=0.5, ge=0.0, description="Quote skew sensitivity to inventory.")
    volatility_multiplier: float = Field(default=1.5, ge=0.0, description="Spread widening weight for volatility.")
    adverse_selection_multiplier: float = Field(
        default=2.0,
        ge=0.0,
        description="Spread widening weight for detected toxic order flow.",
    )

    @model_validator(mode="after")
    def validate_spread_bounds(self) -> StrategyConfig:
        """Ensure min <= base <= max half-spread invariants hold."""
        if self.min_half_spread_bps > self.base_half_spread_bps:
            raise ValueError("min_half_spread_bps cannot exceed base_half_spread_bps")
        if self.base_half_spread_bps > self.max_half_spread_bps:
            raise ValueError("base_half_spread_bps cannot exceed max_half_spread_bps")
        return self


class InventoryConfig(BaseModel):
    """Inventory thresholds and target position settings."""

    max_inventory: int = Field(default=200, gt=0, description="Hard absolute inventory cap (long or short).")
    soft_inventory_limit: int = Field(
        default=120,
        gt=0,
        description="Threshold beyond which aggressive skewing or one-sided quoting begins.",
    )
    target_inventory: int = Field(default=0, description="Desired neutral inventory target.")

    @model_validator(mode="after")
    def validate_inventory_limits(self) -> InventoryConfig:
        """Ensure soft limit does not exceed hard max inventory."""
        if self.soft_inventory_limit > self.max_inventory:
            raise ValueError("soft_inventory_limit cannot exceed max_inventory")
        if abs(self.target_inventory) > self.max_inventory:
            raise ValueError("abs(target_inventory) cannot exceed max_inventory")
        return self


class RiskConfig(BaseModel):
    """Pre-trade and portfolio-level risk controls."""

    max_drawdown_pct: float = Field(default=0.05, gt=0.0, le=1.0, description="Max equity drawdown fraction.")
    daily_loss_limit: float = Field(default=500.0, gt=0.0, description="Absolute realized+unrealized loss stop.")
    max_order_size: int = Field(default=50, gt=0, description="Maximum single-order quantity.")
    kill_switch_enabled: bool = Field(default=True, description="Whether risk breaches halt quoting.")
    max_toxic_flow_score: float = Field(
        default=0.75,
        ge=0.0,
        le=1.0,
        description="Toxicity score threshold above which quoting is restricted.",
    )


class AdverseSelectionConfig(BaseModel):
    """Settings for toxic-flow and adverse-selection estimators."""

    lookback_window: int = Field(default=30, gt=1, description="Rolling window length in steps.")
    vpin_bucket_volume: int = Field(default=50, gt=0, description="Volume bucket size for VPIN approximation.")
    markout_horizon_steps: int = Field(default=5, gt=0, description="Steps after a fill used to score markout.")
    toxicity_threshold: float = Field(default=0.65, ge=0.0, le=1.0, description="Alert threshold for toxic flow.")


class DatabaseConfig(BaseModel):
    """SQLite persistence and batching settings."""

    db_path: Path = Field(default=Path("data/marketmaker.db"), description="Path to SQLite database file.")
    database_batch_size: int = Field(
        default=50,
        ge=1,
        le=5000,
        description="Number of simulation steps buffered before flushing one atomic SQLite batch.",
    )
    database_busy_timeout_ms: int = Field(
        default=30000,
        ge=100,
        le=120000,
        description="SQLite busy_timeout pragma in milliseconds.",
    )
    database_checkpoint_interval: int = Field(
        default=10,
        ge=0,
        description="Run PASSIVE WAL checkpoint every N flushed batches (0 disables periodic checkpoints).",
    )


class SecurityConfig(BaseModel):
    """Environment-aware API security and hardening settings."""

    environment: Literal["development", "production"] = Field(
        default="development",
        description="Runtime environment mode; production disables OpenAPI debug docs.",
    )
    cors_allow_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:5174",
            "http://localhost:5174",
        ],
        description="Explicit CORS origin allowlist.",
    )
    max_request_body_bytes: int = Field(
        default=1_048_576,
        ge=1024,
        le=10_485_760,
        description="Maximum allowed HTTP request body size in bytes.",
    )
    enable_docs_in_production: bool = Field(
        default=False,
        description="Keep OpenAPI /docs disabled in production unless explicitly enabled.",
    )


class LoggingConfig(BaseModel):
    """Application logging settings."""

    level: LogLevel = Field(default="INFO", description="Root logging level.")
    json_format: bool = Field(default=False, description="Emit structured JSON logs when enabled.")


class AppConfig(BaseSettings):
    """Top-level validated application configuration."""

    model_config = SettingsConfigDict(
        env_prefix="MM_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    simulation: SimulationConfig = Field(default_factory=SimulationConfig)
    market_microstructure: MarketMicrostructureConfig = Field(default_factory=MarketMicrostructureConfig)
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    inventory: InventoryConfig = Field(default_factory=InventoryConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    adverse_selection: AdverseSelectionConfig = Field(default_factory=AdverseSelectionConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


def load_config(config_path: Path | str | None = None) -> AppConfig:
    """Load configuration from a YAML file and apply environment variable overrides.

    Args:
        config_path: Optional path to a YAML configuration file. Defaults to
            ``config/default.yaml`` when present.

    Returns:
        A validated ``AppConfig`` instance.
    """
    resolved_path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    raw_data: dict[str, Any] = {}

    if resolved_path.exists():
        with resolved_path.open("r", encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
            if isinstance(loaded, dict):
                raw_data = loaded
    elif config_path is not None:
        raise FileNotFoundError(f"Configuration file not found: {resolved_path}")

    return AppConfig(**raw_data)

