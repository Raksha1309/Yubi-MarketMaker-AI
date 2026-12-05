"""Stage 8 unit tests for batched SQLite persistence, WAL tuning, rollback safety, and concurrency."""

from __future__ import annotations

import sqlite3
import threading
from decimal import Decimal
from pathlib import Path

import pytest

from marketmaker.analytics.metrics import StepRecord, TradeMetricRecord
from marketmaker.database import DatabaseManager, DuplicateRecordError, SimulationBatchBuffer
from marketmaker.market.models import MarketEvent, MarketRegime, OrderSide
from marketmaker.orderbook.models import Order, OrderStatus, OrderType
from marketmaker.risk.models import RiskAction, RiskDecision, RiskLimitStatus

pytestmark = pytest.mark.unit


def _sample_step_payload(step: int, seq: int) -> dict[str, object]:
    event = MarketEvent(
        step=step,
        timestamp=float(step),
        previous_mid_price=100.0,
        mid_price=100.0 + step * 0.05,
        price_change=0.05,
        volatility=0.12,
        drift=0.0,
        regime=MarketRegime.NORMAL,
        orders=(),
    )
    buy_order = Order(
        order_id=f"ord-b-{step}",
        owner_id="mm_agent",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("99.90"),
        original_quantity=10,
        remaining_quantity=0,
        filled_quantity=10,
        timestamp=float(step),
        sequence_number=seq,
        status=OrderStatus.FILLED,
    )
    sell_order = Order(
        order_id=f"ord-s-{step}",
        owner_id="adversary",
        side=OrderSide.SELL,
        order_type=OrderType.MARKET,
        price=None,
        original_quantity=10,
        remaining_quantity=0,
        filled_quantity=10,
        timestamp=float(step),
        sequence_number=seq + 1,
        status=OrderStatus.FILLED,
    )
    trade = TradeMetricRecord(
        trade_id=f"trd-{step}",
        step=step,
        timestamp=float(step),
        side=OrderSide.BUY,
        quantity=10,
        execution_price=Decimal("99.90"),
        mid_price_at_fill=Decimal("100.00"),
        execution_spread=Decimal("0.20"),
        fee_paid=Decimal("0.10"),
        realized_pnl_delta=Decimal("0.00"),
        is_closing_trade=False,
    )
    step_rec = StepRecord(
        step=step,
        timestamp=float(step),
        regime=MarketRegime.NORMAL,
        mid_price=Decimal("100.05"),
        mark_price=Decimal("100.05"),
        inventory=10 * step,
        cash=Decimal("9000.00"),
        equity=Decimal("10000.00"),
        gross_exposure=Decimal("1000.50"),
        inventory_utilization=Decimal("0.10"),
        realized_pnl=Decimal("0.00"),
        unrealized_pnl=Decimal("0.00"),
        total_pnl=Decimal("0.00"),
        risk_action=RiskAction.NORMAL,
        limit_status=RiskLimitStatus.NORMAL,
        toxicity_score=Decimal("0.15"),
        cumulative_fees=Decimal("0.10") * step,
    )
    decision = RiskDecision(
        primary_action=RiskAction.NORMAL,
        actions=(RiskAction.NORMAL,),
        limit_status=RiskLimitStatus.NORMAL,
        allow_bid=True,
        allow_ask=True,
        cancel_existing_quotes=False,
        kill_switch_active=False,
        spread_multiplier=Decimal("1.0"),
        size_multiplier=Decimal("1.0"),
        toxicity_score=Decimal("0.15"),
        reasons=("normal",),
    )
    return {
        "event": event,
        "touched_orders": [buy_order, sell_order],
        "new_trades": [(trade, buy_order.order_id, sell_order.order_id)],
        "step_record": step_rec,
        "decision": decision,
        "quoted_bid": Decimal("99.90"),
        "quoted_ask": Decimal("100.10"),
        "quoted_spread": Decimal("0.20"),
        "reservation_price": Decimal("100.00"),
    }


def test_wal_mode_and_batched_atomic_flush(tmp_path: Path) -> None:
    """File-backed DB uses WAL + busy_timeout and flushes multi-step batches atomically."""
    db_path = tmp_path / "stage8_wal.db"
    db = DatabaseManager(db_path, batch_size=3, busy_timeout_ms=15000, checkpoint_interval=2)

    conn = sqlite3.connect(db_path)
    try:
        journal = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    finally:
        conn.close()
    assert str(journal).lower() == "wal"

    db.create_session(
        session_id="sess-batch",
        status="RUNNING",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=7,
        num_steps=4,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000.00"),
        config={"seed": 7},
    )

    buf = SimulationBatchBuffer()
    for step in range(1, 5):
        buf.add_step(**_sample_step_payload(step, step * 2 - 1))

    assert buf.step_count == 4
    elapsed_ms = db.flush_simulation_batch("sess-batch", buf, latest_steps_completed=4)
    assert elapsed_ms >= 0.0
    assert buf.is_empty

    detail = db.get_session("sess-batch")
    assert detail is not None
    assert detail["steps_completed"] == 4
    assert len(db.get_orders("sess-batch")) == 8
    assert len(db.get_trades("sess-batch")) == 4
    assert len(db.get_inventory_snapshots("sess-batch")) == 4
    assert len(db.get_risk_decisions("sess-batch")) == 4

    metrics = db.get_db_metrics()
    assert metrics["batch_size"] == 3
    assert metrics["busy_timeout_ms"] == 15000
    assert metrics["batch_flush_count"] == 1
    assert metrics["transaction_failure_count"] == 0
    db.close()


def test_batch_rollback_on_duplicate_or_constraint_failure(tmp_path: Path) -> None:
    """Failed batch flush rolls back all tables in that batch and increments failure metrics."""
    db = DatabaseManager(tmp_path / "rollback.db", batch_size=5)
    db.create_session(
        session_id="sess-rb",
        status="RUNNING",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=1,
        num_steps=2,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000.00"),
        config={},
    )

    first_buf = SimulationBatchBuffer()
    first_buf.add_step(**_sample_step_payload(1, 1))
    db.flush_simulation_batch("sess-rb", first_buf, latest_steps_completed=1)

    # Duplicate step=1 in a new batch containing step=2 as well must roll back completely
    bad_buf = SimulationBatchBuffer()
    bad_buf.add_step(**_sample_step_payload(2, 3))
    bad_buf.add_step(**_sample_step_payload(1, 5))

    with pytest.raises(DuplicateRecordError):
        db.flush_simulation_batch("sess-rb", bad_buf, latest_steps_completed=2)

    assert len(db.get_inventory_snapshots("sess-rb")) == 1
    assert len(db.get_trades("sess-rb")) == 1
    assert db.get_session("sess-rb")["steps_completed"] == 1
    assert db.get_db_metrics()["transaction_failure_count"] >= 1


def test_concurrent_reads_during_batched_writes(tmp_path: Path) -> None:
    """Concurrent reader and writer threads share WAL SQLite database without lock failures."""
    db = DatabaseManager(tmp_path / "concurrent.db", batch_size=5, busy_timeout_ms=10000)
    db.create_session(
        session_id="sess-conc",
        status="RUNNING",
        strategy_name="adaptive",
        scenario="NORMAL",
        seed=9,
        num_steps=20,
        fee_rate_bps=Decimal("1.0"),
        initial_capital=Decimal("10000.00"),
        config={},
    )

    errors: list[Exception] = []

    def writer() -> None:
        try:
            buf = SimulationBatchBuffer()
            for step in range(1, 21):
                buf.add_step(**_sample_step_payload(step, step * 2 - 1))
                if buf.step_count >= 5:
                    db.flush_simulation_batch("sess-conc", buf, latest_steps_completed=step)
            if not buf.is_empty:
                db.flush_simulation_batch("sess-conc", buf, latest_steps_completed=20)
        except Exception as exc:  # pragma: no cover - assertion checks emptiness
            errors.append(exc)

    def reader() -> None:
        try:
            for _ in range(25):
                db.list_sessions(limit=10)
                db.get_inventory_snapshots("sess-conc")
                db.ping()
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    wt = threading.Thread(target=writer)
    rt = threading.Thread(target=reader)
    wt.start()
    rt.start()
    wt.join()
    rt.join()

    assert errors == []
    assert len(db.get_inventory_snapshots("sess-conc")) == 20
    db.close()
