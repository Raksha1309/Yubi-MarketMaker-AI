"""Strongly typed models and domain exceptions for the Limit Order Book and Execution Engine."""

from __future__ import annotations

import math
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from marketmaker.market.models import OrderSide


class OrderBookError(Exception):
    """Base exception for all order book and execution engine errors."""


class DuplicateOrderError(OrderBookError):
    """Raised when attempting to submit or add an order with an existing order_id."""


class InvalidOrderError(OrderBookError):
    """Raised when an order fails structural, price, quantity, or crossing validation."""


class InvalidTickSizeError(InvalidOrderError):
    """Raised when a limit order price does not align with the configured tick size."""


class InvalidOrderStateError(OrderBookError):
    """Raised when an operation is invalid for the order's current lifecycle status."""


class OrderNotFoundError(OrderBookError):
    """Raised when referencing an order_id that does not exist in the order book."""


class OrderType(str, Enum):
    """Supported order execution types."""

    LIMIT = "LIMIT"
    MARKET = "MARKET"


class OrderStatus(str, Enum):
    """Lifecycle states of an order."""

    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"


class SelfTradePreventionPolicy(str, Enum):
    """Explicit self-trade prevention rule when incoming and resting owner_id match."""

    CANCEL_INCOMING = "CANCEL_INCOMING"
    CANCEL_RESTING = "CANCEL_RESTING"


class OrderBookConfig(BaseModel):
    """Configuration for tick granularity and self-trade prevention."""

    model_config = ConfigDict(frozen=True)

    tick_size: Decimal = Field(
        default=Decimal("0.01"),
        gt=Decimal("0"),
        description="Minimum allowed price increment for limit orders.",
    )
    enforce_tick_size: bool = Field(
        default=True,
        description="Whether limit order prices must be exact multiples of tick_size.",
    )
    self_trade_prevention: SelfTradePreventionPolicy = Field(
        default=SelfTradePreventionPolicy.CANCEL_INCOMING,
        description="Rule applied when an incoming order would match a resting order with the same owner_id.",
    )

    @field_validator("tick_size")
    @classmethod
    def validate_finite_tick_size(cls, value: Decimal) -> Decimal:
        """Ensure tick_size is finite and strictly positive."""
        if not value.is_finite() or value <= Decimal("0"):
            raise ValueError(f"tick_size must be finite and positive, got {value}.")
        return value


class Order(BaseModel):
    """Immutable, validated representation of a limit or market order."""

    model_config = ConfigDict(frozen=True)

    order_id: str = Field(..., min_length=1, description="Unique order identifier.")
    owner_id: str = Field(..., min_length=1, description="Identifier of the submitting participant.")
    side: OrderSide = Field(..., description="Order direction (BUY or SELL).")
    order_type: OrderType = Field(..., description="LIMIT or MARKET.")
    price: Decimal | None = Field(
        default=None,
        description="Limit price (> 0) for LIMIT orders; must be None for MARKET orders.",
    )
    original_quantity: int = Field(..., gt=0, description="Initial submitted order quantity.")
    remaining_quantity: int = Field(..., ge=0, description="Unfilled quantity remaining.")
    filled_quantity: int = Field(default=0, ge=0, description="Cumulative filled quantity.")
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False, description="Submission timestamp.")
    sequence_number: int = Field(..., ge=0, description="Monotonic book/engine sequence number.")
    status: OrderStatus = Field(default=OrderStatus.NEW, description="Current order lifecycle state.")

    @field_validator("order_id", "owner_id")
    @classmethod
    def validate_non_blank_identifier(cls, value: str) -> str:
        """Reject whitespace-only identifiers."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Identifier must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_order_invariants(self) -> Order:
        """Enforce price, quantity conservation, and status consistency invariants."""
        if self.order_type == OrderType.LIMIT:
            if self.price is None:
                raise ValueError("LIMIT orders must specify a positive price.")
            if not self.price.is_finite() or self.price <= Decimal("0"):
                raise ValueError(f"LIMIT order price must be finite and > 0, got {self.price}.")
        elif self.price is not None:
            raise ValueError("MARKET orders must not specify a limit price.")

        if self.filled_quantity + self.remaining_quantity != self.original_quantity:
            raise ValueError(
                f"Quantity conservation violated: filled ({self.filled_quantity}) + "
                f"remaining ({self.remaining_quantity}) != original ({self.original_quantity})."
            )

        if self.status == OrderStatus.NEW:
            if self.filled_quantity != 0 or self.remaining_quantity != self.original_quantity:
                raise ValueError("NEW orders must have filled_quantity=0 and remaining_quantity=original_quantity.")
        elif self.status == OrderStatus.PARTIALLY_FILLED:
            if self.filled_quantity <= 0 or self.remaining_quantity <= 0:
                raise ValueError("PARTIALLY_FILLED orders must have filled_quantity > 0 and remaining_quantity > 0.")
        elif self.status == OrderStatus.FILLED:
            if self.filled_quantity != self.original_quantity or self.remaining_quantity != 0:
                raise ValueError("FILLED orders must have filled_quantity=original_quantity and remaining_quantity=0.")
        elif self.status == OrderStatus.CANCELLED:
            if self.remaining_quantity <= 0:
                raise ValueError("CANCELLED orders must retain positive remaining_quantity > 0.")

        return self

    @property
    def is_active(self) -> bool:
        """Return True if the order can still rest or execute in the book."""
        return self.status in {OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED} and self.remaining_quantity > 0


class Trade(BaseModel):
    """Immutable record of an atomic match between a buy order and a sell order."""

    model_config = ConfigDict(frozen=True)

    trade_id: str = Field(..., min_length=1, description="Unique trade identifier.")
    buy_order_id: str = Field(..., min_length=1, description="Order ID of the buying side.")
    sell_order_id: str = Field(..., min_length=1, description="Order ID of the selling side.")
    execution_price: Decimal = Field(..., gt=Decimal("0"), description="Execution price (> 0).")
    execution_quantity: int = Field(..., gt=0, description="Executed quantity (> 0).")
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False, description="Execution timestamp.")

    @field_validator("trade_id", "buy_order_id", "sell_order_id")
    @classmethod
    def validate_non_blank_trade_ids(cls, value: str) -> str:
        """Reject whitespace-only trade/order identifiers."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Trade and order identifiers must not be blank.")
        return stripped

    @field_validator("execution_price")
    @classmethod
    def validate_finite_execution_price(cls, value: Decimal) -> Decimal:
        """Ensure execution_price is finite and positive."""
        if not value.is_finite() or value <= Decimal("0"):
            raise ValueError(f"execution_price must be finite and positive, got {value}.")
        return value

    @model_validator(mode="after")
    def validate_distinct_orders(self) -> Trade:
        """Prevent a trade referencing the exact same order_id on both sides."""
        if self.buy_order_id == self.sell_order_id:
            raise ValueError("buy_order_id and sell_order_id must be distinct.")
        if not math.isfinite(self.timestamp) or self.timestamp < 0.0:
            raise ValueError(f"Invalid trade timestamp: {self.timestamp}")
        return self


class PriceLevelSnapshot(BaseModel):
    """Aggregated resting depth at a single price level."""

    model_config = ConfigDict(frozen=True)

    price: Decimal = Field(..., gt=Decimal("0"))
    total_quantity: int = Field(..., gt=0)
    order_count: int = Field(..., gt=0)


class OrderBookDepth(BaseModel):
    """Top-of-book and level-by-level market depth snapshot."""

    model_config = ConfigDict(frozen=True)

    bids: tuple[PriceLevelSnapshot, ...] = Field(default_factory=tuple)
    asks: tuple[PriceLevelSnapshot, ...] = Field(default_factory=tuple)
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    spread: Decimal | None = None
    mid_price: Decimal | None = None


class ExecutionRequest(BaseModel):
    """Clean, validated submission request usable by market flow or future strategies."""

    model_config = ConfigDict(frozen=True)

    order_id: str = Field(..., min_length=1)
    owner_id: str = Field(..., min_length=1)
    side: OrderSide
    order_type: OrderType
    quantity: int = Field(..., gt=0)
    timestamp: float = Field(..., ge=0.0, allow_inf_nan=False)
    price: Decimal | None = None

    @model_validator(mode="after")
    def validate_request_price(self) -> ExecutionRequest:
        """Validate price presence and positivity against order_type."""
        if self.order_type == OrderType.LIMIT:
            if self.price is None or not self.price.is_finite() or self.price <= Decimal("0"):
                raise ValueError("LIMIT ExecutionRequest requires a finite positive price.")
        elif self.price is not None:
            raise ValueError("MARKET ExecutionRequest must have price=None.")
        return self


class ExecutionResult(BaseModel):
    """Structured outcome returned after atomically processing one order."""

    model_config = ConfigDict(frozen=True)

    order: Order
    trades: tuple[Trade, ...] = Field(default_factory=tuple)
    filled_quantity: int = Field(..., ge=0)
    remaining_quantity: int = Field(..., ge=0)
    resting: bool
    cancelled_remainder: bool
    self_trade_prevented: bool = False

