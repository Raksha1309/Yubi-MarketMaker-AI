"""Typed Pydantic v2 models and exceptions for inventory, adverse selection, and risk control."""

from __future__ import annotations

from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from marketmaker.market.models import OrderSide


class RiskError(Exception):
    """Base exception for risk, inventory, and adverse-selection errors."""


class DuplicateTradeError(RiskError):
    """Raised when attempting to process the same trade_id twice in strict mode."""


class LookAheadError(RiskError):
    """Raised if an observation or evaluation attempts to move backward in time/steps."""


class RiskLimitStatus(str, Enum):
    """Portfolio and inventory limit status."""

    NORMAL = "NORMAL"
    INVENTORY_WARNING = "INVENTORY_WARNING"
    INVENTORY_LIMIT = "INVENTORY_LIMIT"
    LOSS_LIMIT = "LOSS_LIMIT"


class RiskAction(str, Enum):
    """Structured risk control actions produced by the RiskDecisionEngine."""

    NORMAL = "NORMAL"
    REDUCE_QUOTE_SIZE = "REDUCE_QUOTE_SIZE"
    WIDEN_SPREAD = "WIDEN_SPREAD"
    PAUSE_BUY = "PAUSE_BUY"
    PAUSE_SELL = "PAUSE_SELL"
    CANCEL_QUOTES = "CANCEL_QUOTES"
    KILL_SWITCH = "KILL_SWITCH"


class InventoryConfig(BaseModel):
    """Validated configuration for inventory accounting and portfolio risk limits."""

    model_config = ConfigDict(frozen=True)

    owner_id: str = Field(default="market_maker", min_length=1)
    initial_cash: Decimal = Field(default=Decimal("0"))
    max_abs_inventory: int = Field(default=100, gt=0)
    inventory_warning_ratio: Decimal = Field(
        default=Decimal("0.70"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    max_gross_exposure: Decimal = Field(default=Decimal("15000.00"), gt=Decimal("0"))
    exposure_warning_ratio: Decimal = Field(
        default=Decimal("0.75"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    max_concentration_ratio: Decimal = Field(
        default=Decimal("1.0"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    max_loss_limit: Decimal = Field(
        default=Decimal("500.00"),
        gt=Decimal("0"),
        description="Maximum permitted cumulative loss (total_pnl <= -max_loss_limit triggers LOSS_LIMIT).",
    )
    loss_warning_ratio: Decimal = Field(
        default=Decimal("0.70"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )

    @field_validator("owner_id")
    @classmethod
    def validate_owner_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("owner_id must not be blank.")
        return stripped

    @field_validator(
        "initial_cash",
        "inventory_warning_ratio",
        "max_gross_exposure",
        "exposure_warning_ratio",
        "max_concentration_ratio",
        "max_loss_limit",
        "loss_warning_ratio",
    )
    @classmethod
    def validate_finite_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Decimal parameter must be finite, got {value}.")
        return value


class InventorySnapshot(BaseModel):
    """Immutable point-in-time snapshot of inventory, cash, exposure, and P&L."""

    model_config = ConfigDict(frozen=True)

    owner_id: str
    mark_price: Decimal = Field(..., gt=Decimal("0"))
    inventory: int
    cash: Decimal
    initial_cash: Decimal
    average_entry_price: Decimal = Field(..., ge=Decimal("0"))
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_pnl: Decimal
    equity: Decimal
    signed_exposure: Decimal
    gross_exposure: Decimal = Field(..., ge=Decimal("0"))
    inventory_utilization: Decimal = Field(..., ge=Decimal("0"))
    exposure_utilization: Decimal = Field(..., ge=Decimal("0"))
    concentration_ratio: Decimal = Field(..., ge=Decimal("0"))
    trade_count: int = Field(..., ge=0)
    buy_volume: int = Field(..., ge=0)
    sell_volume: int = Field(..., ge=0)


class LimitCheckResult(BaseModel):
    """Result of evaluating portfolio state or a candidate order against risk limits."""

    model_config = ConfigDict(frozen=True)

    status: RiskLimitStatus
    allowed: bool
    reasons: tuple[str, ...] = Field(default_factory=tuple)


class AdverseSelectionConfig(BaseModel):
    """Validated configuration for post-trade markout and toxicity detection."""

    model_config = ConfigDict(frozen=True)

    markout_horizon_steps: int = Field(default=5, ge=1)
    rolling_window: int = Field(default=20, ge=1)
    ewma_alpha: Decimal = Field(
        default=Decimal("0.30"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    adverse_markout_threshold: Decimal = Field(
        default=Decimal("0"),
        le=Decimal("0"),
        description="A markout strictly below this threshold is classified as adverse.",
    )
    markout_scale: Decimal = Field(
        default=Decimal("0.50"),
        gt=Decimal("0"),
        description="Reference markout magnitude used to normalize EWMA loss into [0, 1].",
    )
    min_samples_for_toxicity: int = Field(default=3, ge=1)
    sustained_adverse_streak: int = Field(default=3, ge=1)
    toxicity_warning_threshold: Decimal = Field(
        default=Decimal("0.45"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    side_pause_threshold: Decimal = Field(
        default=Decimal("0.75"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    critical_toxicity_threshold: Decimal = Field(
        default=Decimal("0.88"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )

    @field_validator(
        "ewma_alpha",
        "adverse_markout_threshold",
        "markout_scale",
        "toxicity_warning_threshold",
        "side_pause_threshold",
        "critical_toxicity_threshold",
    )
    @classmethod
    def validate_finite_as_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Decimal parameter must be finite, got {value}.")
        return value

    @model_validator(mode="after")
    def validate_threshold_ordering(self) -> AdverseSelectionConfig:
        if self.toxicity_warning_threshold > self.critical_toxicity_threshold:
            raise ValueError("toxicity_warning_threshold cannot exceed critical_toxicity_threshold.")
        return self


class PendingFillObservation(BaseModel):
    """Recorded fill awaiting future mid-price observation after horizon_steps."""

    model_config = ConfigDict(frozen=True)

    trade_id: str = Field(..., min_length=1)
    side: OrderSide
    quantity: int = Field(..., gt=0)
    fill_step: int = Field(..., ge=0)
    target_step: int = Field(..., ge=1)
    fill_timestamp: float = Field(..., ge=0.0, allow_inf_nan=False)
    mid_price_at_fill: Decimal = Field(..., gt=Decimal("0"))


class MarkoutRecord(BaseModel):
    """Finalized post-trade markout observation computed only after horizon elapses."""

    model_config = ConfigDict(frozen=True)

    trade_id: str
    side: OrderSide
    quantity: int = Field(..., gt=0)
    fill_step: int = Field(..., ge=0)
    evaluated_step: int = Field(..., ge=1)
    mid_price_at_fill: Decimal = Field(..., gt=Decimal("0"))
    future_mid_price: Decimal = Field(..., gt=Decimal("0"))
    markout: Decimal
    is_adverse: bool


class AdverseSelectionSnapshot(BaseModel):
    """Immutable summary of finalized historical adverse-selection metrics."""

    model_config = ConfigDict(frozen=True)

    current_step: int = Field(..., ge=0)
    pending_count: int = Field(..., ge=0)
    evaluated_count: int = Field(..., ge=0)
    rolling_count: int = Field(..., ge=0)
    rolling_mean_markout: Decimal
    ewma_markout: Decimal
    adverse_frequency: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    consecutive_adverse_count: int = Field(..., ge=0)
    sustained_toxicity: bool
    toxicity_score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    buy_ewma_markout: Decimal
    sell_ewma_markout: Decimal
    buy_adverse_frequency: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    sell_adverse_frequency: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    buy_toxicity_score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    sell_toxicity_score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))


class RiskDecisionConfig(BaseModel):
    """Parameters governing combined risk-control responses."""

    model_config = ConfigDict(frozen=True)

    tick_size: Decimal = Field(default=Decimal("0.01"), gt=Decimal("0"))
    warning_spread_multiplier: Decimal = Field(default=Decimal("1.50"), ge=Decimal("1"))
    toxicity_spread_multiplier: Decimal = Field(default=Decimal("2.50"), ge=Decimal("1"))
    warning_size_multiplier: Decimal = Field(
        default=Decimal("0.50"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    toxicity_size_multiplier: Decimal = Field(
        default=Decimal("0.50"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    latch_kill_switch: bool = Field(
        default=True,
        description="Once LOSS_LIMIT triggers KILL_SWITCH, remain halted until explicit reset.",
    )

    @field_validator(
        "tick_size",
        "warning_spread_multiplier",
        "toxicity_spread_multiplier",
        "warning_size_multiplier",
        "toxicity_size_multiplier",
    )
    @classmethod
    def validate_finite_risk_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Decimal parameter must be finite, got {value}.")
        return value


class RiskDecision(BaseModel):
    """Deterministic risk control decision combining limits, P&L, and toxicity."""

    model_config = ConfigDict(frozen=True)

    primary_action: RiskAction
    actions: tuple[RiskAction, ...]
    limit_status: RiskLimitStatus
    allow_bid: bool
    allow_ask: bool
    max_bid_size: int | None = Field(default=None, ge=0)
    max_ask_size: int | None = Field(default=None, ge=0)
    spread_multiplier: Decimal = Field(..., ge=Decimal("1"))
    size_multiplier: Decimal = Field(..., gt=Decimal("0"), le=Decimal("1"))
    cancel_existing_quotes: bool
    kill_switch_active: bool
    toxicity_score: Decimal = Field(..., ge=Decimal("0"), le=Decimal("1"))
    reasons: tuple[str, ...] = Field(default_factory=tuple)

