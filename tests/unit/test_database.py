"""Unit tests for the SQLite persistence layer (`DatabaseManager`)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from marketmaker.analytics import BenchmarkConfig, BenchmarkRunner, BenchmarkScenario
from marketmaker.analytics.metrics import PerformanceMetrics, StepRecord, TradeMetricRecord
from marketmaker.database import DatabaseManager, DuplicateRecordError
from marketmaker.market.models import MarketEvent, MarketRegime, OrderSide
from marketmaker.orderbook.models import Order, OrderStatus, OrderType
from marketmaker.risk.models import RiskAction, RiskDecision, RiskLimitStatus

pytestmark = pytest.mark.unit


def test_schema_initialization_and_session_roundtrip(tmp_path: Path) -> None:
    """Database initializes tables and supports session, event, order, trade, risk, and metrics persistence."""
    db = DatabaseManager(tmp_path / "test.db")
    db.create_session(
        session_id="sess-1",
        status="RUNNING",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=42,
        num_steps=10,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000.00"),
        config={"seed": 42},
    )

    event = MarketEvent(
        step=1,
        timestamp=1.0,
        previous_mid_price=100.0,
        mid_price=100.2,
        price_change=0.2,
        volatility=0.15,
        drift=0.0,
        regime=MarketRegime.NORMAL,
        orders=(),
    )
    db.insert_market_event("sess-1", event)

    order_new = Order(
        order_id="ord-1",
        owner_id="mm_agent",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("100.00"),
        original_quantity=10,
        remaining_quantity=10,
        filled_quantity=0,
        timestamp=1.0,
        sequence_number=1,
        status=OrderStatus.NEW,
    )
    db.upsert_orders("sess-1", [order_new])
    order_filled = order_new.model_copy(
        update={"remaining_quantity": 0, "filled_quantity": 10, "status": OrderStatus.FILLED}
    )
    db.upsert_orders("sess-1", [order_filled])

    trade_rec = TradeMetricRecord(
        trade_id="trd-1",
        step=1,
        timestamp=1.0,
        side=OrderSide.BUY,
        quantity=10,
        execution_price=Decimal("100.00"),
        mid_price_at_fill=Decimal("100.20"),
        execution_spread=Decimal("0.40"),
        fee_paid=Decimal("0.10"),
        realized_pnl_delta=Decimal("0"),
        is_closing_trade=False,
    )
    db.insert_trades("sess-1", [(trade_rec, "ord-1", "flow-1")])

    step_rec = StepRecord(
        step=1,
        timestamp=1.0,
        regime="NORMAL",
        mid_price=Decimal("100.20"),
        cash=Decimal("8999.90"),
        inventory=10,
        realized_pnl=Decimal("-0.10"),
        unrealized_pnl=Decimal("2.00"),
        total_pnl=Decimal("1.90"),
        equity=Decimal("10001.90"),
        gross_exposure=Decimal("1002.00"),
        inventory_utilization=Decimal("0.10"),
        quoted_bid=Decimal("100.00"),
        quoted_ask=Decimal("100.40"),
        quoted_spread=Decimal("0.40"),
        risk_action=RiskAction.NORMAL,
        limit_status=RiskLimitStatus.NORMAL,
        toxicity_score=Decimal("0.0"),
        cumulative_fees=Decimal("0.10"),
        step_latency_ms=0.25,
    )
    db.insert_inventory_snapshot("sess-1", step_rec)

    decision = RiskDecision(
        primary_action=RiskAction.NORMAL,
        actions=(RiskAction.NORMAL,),
        limit_status=RiskLimitStatus.NORMAL,
        allow_bid=True,
        allow_ask=True,
        max_bid_size=90,
        max_ask_size=100,
        spread_multiplier=Decimal("1"),
        size_multiplier=Decimal("1"),
        cancel_existing_quotes=False,
        kill_switch_active=False,
        toxicity_score=Decimal("0.0"),
    )
    db.insert_risk_decision(
        "sess-1",
        step=1,
        timestamp=1.0,
        decision=decision,
        quoted_bid=Decimal("100.00"),
        quoted_ask=Decimal("100.40"),
        quoted_spread=Decimal("0.40"),
        reservation_price=Decimal("100.20"),
    )

    metrics = PerformanceMetrics(
        num_steps=1,
        dt_seconds=1.0,
        fee_rate_bps=Decimal("1.0"),
        zero_fee_assumptions=False,
        initial_capital=Decimal("10000.00"),
        final_equity=Decimal("10001.90"),
        total_pnl=Decimal("1.90"),
        realized_pnl=Decimal("-0.10"),
        unrealized_pnl=Decimal("2.00"),
        total_transaction_costs=Decimal("0.10"),
        max_drawdown_abs=Decimal("0"),
        max_drawdown_pct=0.0,
        trade_count=1,
        closing_trade_count=0,
        winning_trades=0,
        win_rate=0.0,
        average_trade_pnl=Decimal("-0.10"),
        average_inventory=10.0,
        average_abs_inventory=10.0,
        max_abs_inventory=10,
        mean_gross_exposure=Decimal("1002.00"),
        max_gross_exposure=Decimal("1002.00"),
        mean_inventory_utilization=0.1,
        max_inventory_utilization=0.1,
        submitted_orders=1,
        executed_orders=1,
        partially_filled_orders=0,
        cancelled_orders=0,
        fill_rate=1.0,
        order_fill_rate=1.0,
        average_quoted_spread=Decimal("0.40"),
        average_execution_spread=Decimal("0.40"),
        evaluated_markouts=0,
        mean_markout=Decimal("0"),
        adverse_markout_rate=0.0,
        risk_violations=0,
        limit_breach_steps=0,
        kill_switch_triggered=False,
    )
    db.upsert_performance_metrics("sess-1", metrics, {"steps_per_second": 4000.0})
    db.update_session_status("sess-1", status="COMPLETED", steps_completed=1)

    session = db.get_session("sess-1")
    assert session is not None and session["status"] == "COMPLETED"
    assert len(db.get_market_events("sess-1")) == 1
    assert db.get_orders("sess-1")[0]["status"] == "FILLED"
    assert len(db.get_trades("sess-1")) == 1
    assert len(db.get_inventory_snapshots("sess-1")) == 1
    assert len(db.get_risk_decisions("sess-1")) == 1
    perf = db.get_performance_metrics("sess-1")
    assert perf is not None and Decimal(perf["metrics"]["total_pnl"]) == Decimal("1.90")


def test_duplicate_protection_and_benchmark_persistence(tmp_path: Path) -> None:
    """Duplicate primary/unique inserts raise DuplicateRecordError; benchmarks persist cleanly."""
    db = DatabaseManager(tmp_path / "dup.db")
    db.create_session(
        session_id="s1",
        status="RUNNING",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=1,
        num_steps=5,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000"),
        config={},
    )

    with pytest.raises(DuplicateRecordError):
        db.create_session(
            session_id="s1",
            status="RUNNING",
            strategy_name="adaptive",
            scenario="NORMAL",
            seed=1,
            num_steps=5,
            fee_rate_bps=Decimal("1.0"),
            initial_capital=Decimal("10000"),
            config={},
        )

    cfg = BenchmarkConfig(
        num_steps=20,
        dev_seeds=(11,),
        eval_seeds=(101,),
        scenarios=(BenchmarkScenario.NORMAL,),
    )
    suite = BenchmarkRunner(cfg).run_all()
    db.save_benchmark_suite("bench-1", suite)

    with pytest.raises(DuplicateRecordError):
        db.save_benchmark_suite("bench-1", suite)

    latest = db.get_latest_benchmark()
    assert latest is not None
    assert latest["benchmark_id"] == "bench-1"
    assert len(latest["runs"]) == 4

