"""Inventory management, adverse selection detection, and risk decision engine."""

from __future__ import annotations

from marketmaker.risk.adverse_selection import AdverseSelectionDetector
from marketmaker.risk.engine import (
    RiskCycleResult,
    RiskDecisionEngine,
    RiskManagedAgentCoordinator,
    build_risk_adjusted_requests,
)
from marketmaker.risk.inventory import InventoryManager
from marketmaker.risk.models import (
    AdverseSelectionConfig,
    AdverseSelectionSnapshot,
    DuplicateTradeError,
    InventoryConfig,
    InventorySnapshot,
    LimitCheckResult,
    LookAheadError,
    MarkoutRecord,
    PendingFillObservation,
    RiskAction,
    RiskDecision,
    RiskDecisionConfig,
    RiskError,
    RiskLimitStatus,
)

__all__ = [
    "AdverseSelectionConfig",
    "AdverseSelectionDetector",
    "AdverseSelectionSnapshot",
    "DuplicateTradeError",
    "InventoryConfig",
    "InventoryManager",
    "InventorySnapshot",
    "LimitCheckResult",
    "LookAheadError",
    "MarkoutRecord",
    "PendingFillObservation",
    "RiskAction",
    "RiskCycleResult",
    "RiskDecision",
    "RiskDecisionConfig",
    "RiskDecisionEngine",
    "RiskError",
    "RiskLimitStatus",
    "RiskManagedAgentCoordinator",
    "build_risk_adjusted_requests",
]
