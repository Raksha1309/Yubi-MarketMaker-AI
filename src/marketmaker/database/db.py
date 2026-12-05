"""SQLite persistence layer for simulation sessions, events, orders, trades, risk, and benchmarks."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from marketmaker.analytics.benchmark import BenchmarkSuiteResult
from marketmaker.analytics.metrics import PerformanceMetrics, StepRecord, TradeMetricRecord
from marketmaker.logging_config import get_logger
from marketmaker.market.models import MarketEvent
from marketmaker.orderbook.models import Order
from marketmaker.risk.models import RiskDecision

logger = get_logger("database.db")


class DatabaseError(Exception):
    """Base exception for SQLite persistence errors."""


class DuplicateRecordError(DatabaseError):
    """Raised when inserting a record with a conflicting primary or unique key."""


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _json_default(obj: Any) -> Any:
    """Serialize Decimal and Path objects safely for JSON columns."""
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Path):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


@dataclass
class SimulationBatchBuffer:
    """In-memory batch buffer coalescing step telemetry for atomic SQLite flushes."""

    market_events: list[MarketEvent] = field(default_factory=list)
    orders_by_id: dict[str, Order] = field(default_factory=dict)
    trades: list[tuple[TradeMetricRecord, str, str]] = field(default_factory=list)
    inventory_snapshots: list[StepRecord] = field(default_factory=list)
    risk_decisions: list[dict[str, Any]] = field(default_factory=list)

    @property
    def step_count(self) -> int:
        return len(self.inventory_snapshots)

    @property
    def is_empty(self) -> bool:
        return not (
            self.market_events
            or self.orders_by_id
            or self.trades
            or self.inventory_snapshots
            or self.risk_decisions
        )

    def add_step(
        self,
        *,
        event: MarketEvent,
        touched_orders: Sequence[Order],
        new_trades: Sequence[tuple[TradeMetricRecord, str, str]],
        step_record: StepRecord,
        decision: RiskDecision,
        quoted_bid: Decimal | None,
        quoted_ask: Decimal | None,
        quoted_spread: Decimal | None,
        reservation_price: Decimal | None,
    ) -> None:
        self.market_events.append(event)
        for order in touched_orders:
            self.orders_by_id[order.order_id] = order
        self.trades.extend(new_trades)
        self.inventory_snapshots.append(step_record)
        self.risk_decisions.append(
            {
                "step": step_record.step,
                "timestamp": step_record.timestamp,
                "decision": decision,
                "quoted_bid": quoted_bid,
                "quoted_ask": quoted_ask,
                "quoted_spread": quoted_spread,
                "reservation_price": reservation_price,
            }
        )

    def clear(self) -> None:
        self.market_events.clear()
        self.orders_by_id.clear()
        self.trades.clear()
        self.inventory_snapshots.clear()
        self.risk_decisions.clear()


class DatabaseManager:
    """Thread-safe SQLite repository with batched atomic transactions and WAL tuning."""

    def __init__(
        self,
        db_path: Path | str = Path("data/marketmaker.db"),
        *,
        batch_size: int = 50,
        busy_timeout_ms: int = 30000,
        checkpoint_interval: int = 10,
    ) -> None:
        """Initialize the database manager and ensure schema tables exist."""
        if batch_size < 1:
            raise ValueError(f"batch_size must be >= 1, got {batch_size}.")
        if busy_timeout_ms < 100:
            raise ValueError(f"busy_timeout_ms must be >= 100, got {busy_timeout_ms}.")
        if checkpoint_interval < 0:
            raise ValueError(f"checkpoint_interval must be >= 0, got {checkpoint_interval}.")

        self._db_path = str(db_path)
        self._batch_size = batch_size
        self._busy_timeout_ms = busy_timeout_ms
        self._checkpoint_interval = checkpoint_interval
        self._write_lock = threading.RLock()

        self._batch_flush_count = 0
        self._total_batch_write_ms = 0.0
        self._last_batch_write_ms = 0.0
        self._transaction_failure_count = 0

        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self.initialize_schema()

    @property
    def db_path(self) -> str:
        """Return configured SQLite database path string."""
        return self._db_path

    @property
    def batch_size(self) -> int:
        return self._batch_size

    @property
    def busy_timeout_ms(self) -> int:
        return self._busy_timeout_ms

    @property
    def checkpoint_interval(self) -> int:
        return self._checkpoint_interval

    def get_db_metrics(self) -> dict[str, Any]:
        """Return observed SQLite batch write and failure telemetry."""
        avg_ms = (
            self._total_batch_write_ms / self._batch_flush_count
            if self._batch_flush_count > 0
            else 0.0
        )
        return {
            "batch_size": self._batch_size,
            "busy_timeout_ms": self._busy_timeout_ms,
            "checkpoint_interval": self._checkpoint_interval,
            "batch_flush_count": self._batch_flush_count,
            "total_batch_write_ms": self._total_batch_write_ms,
            "avg_batch_write_ms": avg_ms,
            "last_batch_write_ms": self._last_batch_write_ms,
            "transaction_failure_count": self._transaction_failure_count,
        }

    def ping(self) -> bool:
        """Verify SQLite database connectivity by executing a lightweight query."""
        conn = self._connect()
        try:
            conn.execute("SELECT 1;").fetchone()
            return True
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        """Open a SQLite connection with foreign keys, busy timeout, and WAL-safe synchronous mode."""
        conn = sqlite3.connect(
            self._db_path,
            timeout=self._busy_timeout_ms / 1000.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms};")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Provide an atomic, write-serialized SQLite transaction context manager."""
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN;")
                yield conn
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                self._transaction_failure_count += 1
                raise DuplicateRecordError(str(exc)) from exc
            except Exception:
                conn.rollback()
                self._transaction_failure_count += 1
                raise
            finally:
                conn.close()

    def checkpoint(self, mode: str = "PASSIVE") -> None:
        """Run a SQLite WAL checkpoint when using a file-backed database."""
        if self._db_path == ":memory:":
            return
        if mode not in {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}:
            raise ValueError(f"Invalid WAL checkpoint mode: {mode}")
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(f"PRAGMA wal_checkpoint({mode});")
            finally:
                conn.close()

    def close(self) -> None:
        """Flush WAL state cleanly on application shutdown."""
        try:
            self.checkpoint("PASSIVE")
        except Exception as exc:
            logger.warning("WAL checkpoint during shutdown failed: %s", exc)

    def initialize_schema(self) -> None:
        """Create all tables and indexes if they do not already exist."""
        schema_sql = """
        CREATE TABLE IF NOT EXISTS simulation_sessions (
            session_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            status TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            scenario TEXT NOT NULL,
            seed INTEGER NOT NULL,
            num_steps INTEGER NOT NULL,
            steps_completed INTEGER NOT NULL DEFAULT 0,
            fee_rate_bps TEXT NOT NULL,
            initial_capital TEXT NOT NULL,
            config_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS market_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            step INTEGER NOT NULL,
            timestamp REAL NOT NULL,
            previous_mid_price REAL NOT NULL,
            mid_price REAL NOT NULL,
            price_change REAL NOT NULL,
            volatility REAL NOT NULL,
            drift REAL NOT NULL,
            regime TEXT NOT NULL,
            order_flow_count INTEGER NOT NULL,
            FOREIGN KEY (session_id) REFERENCES simulation_sessions(session_id) ON DELETE CASCADE,
            UNIQUE (session_id, step)
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            owner_id TEXT NOT NULL,
            side TEXT NOT NULL,
            order_type TEXT NOT NULL,
            price TEXT,
            original_quantity INTEGER NOT NULL,
            remaining_quantity INTEGER NOT NULL,
            filled_quantity INTEGER NOT NULL,
            timestamp REAL NOT NULL,
            sequence_number INTEGER NOT NULL,
            status TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES simulation_sessions(session_id) ON DELETE CASCADE,
            UNIQUE (session_id, order_id)
        );

        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            trade_id TEXT NOT NULL,
            step INTEGER NOT NULL,
            buy_order_id TEXT NOT NULL,
            sell_order_id TEXT NOT NULL,
            side TEXT NOT NULL,
            execution_price TEXT NOT NULL,
            execution_quantity INTEGER NOT NULL,
            mid_price_at_fill TEXT NOT NULL,
            execution_spread TEXT NOT NULL,
            fee_paid TEXT NOT NULL,
            realized_pnl_delta TEXT NOT NULL,
            timestamp REAL NOT NULL,
            FOREIGN KEY (session_id) REFERENCES simulation_sessions(session_id) ON DELETE CASCADE,
            UNIQUE (session_id, trade_id)
        );

        CREATE TABLE IF NOT EXISTS inventory_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            step INTEGER NOT NULL,
            timestamp REAL NOT NULL,
            mark_price TEXT NOT NULL,
            inventory INTEGER NOT NULL,
            cash TEXT NOT NULL,
            realized_pnl TEXT NOT NULL,
            unrealized_pnl TEXT NOT NULL,
            total_pnl TEXT NOT NULL,
            equity TEXT NOT NULL,
            gross_exposure TEXT NOT NULL,
            inventory_utilization TEXT NOT NULL,
            cumulative_fees TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES simulation_sessions(session_id) ON DELETE CASCADE,
            UNIQUE (session_id, step)
        );

        CREATE TABLE IF NOT EXISTS risk_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            step INTEGER NOT NULL,
            timestamp REAL NOT NULL,
            primary_action TEXT NOT NULL,
            actions_json TEXT NOT NULL,
            limit_status TEXT NOT NULL,
            allow_bid INTEGER NOT NULL,
            allow_ask INTEGER NOT NULL,
            spread_multiplier TEXT NOT NULL,
            size_multiplier TEXT NOT NULL,
            cancel_existing_quotes INTEGER NOT NULL,
            kill_switch_active INTEGER NOT NULL,
            toxicity_score TEXT NOT NULL,
            quoted_bid TEXT,
            quoted_ask TEXT,
            quoted_spread TEXT,
            reservation_price TEXT,
            reasons_json TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES simulation_sessions(session_id) ON DELETE CASCADE,
            UNIQUE (session_id, step)
        );

        CREATE TABLE IF NOT EXISTS performance_metrics (
            session_id TEXT PRIMARY KEY,
            metrics_json TEXT NOT NULL,
            latency_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES simulation_sessions(session_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS benchmark_results (
            benchmark_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            fee_rate_bps TEXT NOT NULL,
            num_steps INTEGER NOT NULL,
            dev_seeds_json TEXT NOT NULL,
            eval_seeds_json TEXT NOT NULL,
            summary_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS benchmark_run_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            benchmark_id TEXT NOT NULL,
            split TEXT NOT NULL,
            scenario TEXT NOT NULL,
            seed INTEGER NOT NULL,
            strategy_name TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            latency_json TEXT NOT NULL,
            FOREIGN KEY (benchmark_id) REFERENCES benchmark_results(benchmark_id) ON DELETE CASCADE,
            UNIQUE (benchmark_id, split, scenario, seed, strategy_name)
        );

        CREATE INDEX IF NOT EXISTS idx_market_events_session ON market_events(session_id, step);
        CREATE INDEX IF NOT EXISTS idx_orders_session ON orders(session_id, sequence_number);
        CREATE INDEX IF NOT EXISTS idx_trades_session ON trades(session_id, step);
        CREATE INDEX IF NOT EXISTS idx_inv_session ON inventory_snapshots(session_id, step);
        CREATE INDEX IF NOT EXISTS idx_risk_session ON risk_decisions(session_id, step);
        """
        if self._db_path != ":memory:":
            with self._write_lock:
                conn = self._connect()
                try:
                    conn.execute("PRAGMA journal_mode = WAL;")
                finally:
                    conn.close()
        with self.transaction() as conn:
            conn.executescript(schema_sql)

    def create_session(
        self,
        *,
        session_id: str,
        status: str,
        strategy_name: str,
        scenario: str,
        seed: int,
        num_steps: int,
        fee_rate_bps: Decimal,
        initial_capital: Decimal,
        config: dict[str, Any],
    ) -> None:
        """Insert a new simulation session record."""
        now = _utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO simulation_sessions (
                    session_id, created_at, updated_at, status, strategy_name,
                    scenario, seed, num_steps, steps_completed, fee_rate_bps,
                    initial_capital, config_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    session_id,
                    now,
                    now,
                    status,
                    strategy_name,
                    scenario,
                    seed,
                    num_steps,
                    str(fee_rate_bps),
                    str(initial_capital),
                    json.dumps(config, default=_json_default),
                ),
            )

    def update_session_status(
        self,
        session_id: str,
        *,
        status: str,
        steps_completed: int,
    ) -> None:
        """Update lifecycle status and progress count for an existing session."""
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE simulation_sessions
                SET status = ?, steps_completed = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (status, steps_completed, _utc_now_iso(), session_id),
            )

    def insert_market_event(self, session_id: str, event: MarketEvent) -> None:
        """Persist a single ``MarketEvent`` for ``session_id``."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO market_events (
                    session_id, step, timestamp, previous_mid_price, mid_price,
                    price_change, volatility, drift, regime, order_flow_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    event.step,
                    event.timestamp,
                    event.previous_mid_price,
                    event.mid_price,
                    event.price_change,
                    event.volatility,
                    event.drift,
                    event.regime.value,
                    len(event.orders),
                ),
            )

    def upsert_orders(self, session_id: str, orders: Sequence[Order]) -> None:
        """Insert or update order lifecycle records for ``session_id``."""
        if not orders:
            return
        rows = [
            (
                session_id,
                order.order_id,
                order.owner_id,
                order.side.value,
                order.order_type.value,
                str(order.price) if order.price is not None else None,
                order.original_quantity,
                order.remaining_quantity,
                order.filled_quantity,
                order.timestamp,
                order.sequence_number,
                order.status.value,
            )
            for order in orders
        ]
        with self.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO orders (
                    session_id, order_id, owner_id, side, order_type, price,
                    original_quantity, remaining_quantity, filled_quantity,
                    timestamp, sequence_number, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, order_id) DO UPDATE SET
                    remaining_quantity = excluded.remaining_quantity,
                    filled_quantity = excluded.filled_quantity,
                    status = excluded.status
                """,
                rows,
            )

    def insert_trades(
        self,
        session_id: str,
        trades: Sequence[tuple[TradeMetricRecord, str, str]],
    ) -> None:
        """Persist trade records as ``(TradeMetricRecord, buy_order_id, sell_order_id)`` tuples."""
        if not trades:
            return
        rows = [
            (
                session_id,
                rec.trade_id,
                rec.step,
                buy_id,
                sell_id,
                rec.side.value,
                str(rec.execution_price),
                rec.quantity,
                str(rec.mid_price_at_fill),
                str(rec.execution_spread),
                str(rec.fee_paid),
                str(rec.realized_pnl_delta),
                rec.timestamp,
            )
            for rec, buy_id, sell_id in trades
        ]
        with self.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO trades (
                    session_id, trade_id, step, buy_order_id, sell_order_id,
                    side, execution_price, execution_quantity, mid_price_at_fill,
                    execution_spread, fee_paid, realized_pnl_delta, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    def insert_inventory_snapshot(self, session_id: str, step_record: StepRecord) -> None:
        """Persist a per-step inventory & P&L snapshot."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO inventory_snapshots (
                    session_id, step, timestamp, mark_price, inventory, cash,
                    realized_pnl, unrealized_pnl, total_pnl, equity,
                    gross_exposure, inventory_utilization, cumulative_fees
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    step_record.step,
                    step_record.timestamp,
                    str(step_record.mid_price),
                    step_record.inventory,
                    str(step_record.cash),
                    str(step_record.realized_pnl),
                    str(step_record.unrealized_pnl),
                    str(step_record.total_pnl),
                    str(step_record.equity),
                    str(step_record.gross_exposure),
                    str(step_record.inventory_utilization),
                    str(step_record.cumulative_fees),
                ),
            )

    def insert_risk_decision(
        self,
        session_id: str,
        *,
        step: int,
        timestamp: float,
        decision: RiskDecision,
        quoted_bid: Decimal | None,
        quoted_ask: Decimal | None,
        quoted_spread: Decimal | None,
        reservation_price: Decimal | None,
    ) -> None:
        """Persist a per-step risk decision and quote diagnostic record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO risk_decisions (
                    session_id, step, timestamp, primary_action, actions_json,
                    limit_status, allow_bid, allow_ask, spread_multiplier,
                    size_multiplier, cancel_existing_quotes, kill_switch_active,
                    toxicity_score, quoted_bid, quoted_ask, quoted_spread,
                    reservation_price, reasons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    step,
                    timestamp,
                    decision.primary_action.value,
                    json.dumps([a.value for a in decision.actions]),
                    decision.limit_status.value,
                    int(decision.allow_bid),
                    int(decision.allow_ask),
                    str(decision.spread_multiplier),
                    str(decision.size_multiplier),
                    int(decision.cancel_existing_quotes),
                    int(decision.kill_switch_active),
                    str(decision.toxicity_score),
                    str(quoted_bid) if quoted_bid is not None else None,
                    str(quoted_ask) if quoted_ask is not None else None,
                    str(quoted_spread) if quoted_spread is not None else None,
                    str(reservation_price) if reservation_price is not None else None,
                    json.dumps(list(decision.reasons)),
                ),
            )

    def upsert_performance_metrics(
        self,
        session_id: str,
        metrics: PerformanceMetrics,
        latency: dict[str, Any],
    ) -> None:
        """Insert or update computed performance and latency metrics for a session."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO performance_metrics (session_id, metrics_json, latency_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    metrics_json = excluded.metrics_json,
                    latency_json = excluded.latency_json,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    json.dumps(metrics.model_dump(mode="json"), default=_json_default),
                    json.dumps(latency, default=_json_default),
                    _utc_now_iso(),
                ),
            )

    def flush_simulation_batch(
        self,
        session_id: str,
        batch: SimulationBatchBuffer,
        *,
        latest_steps_completed: int | None = None,
    ) -> float:
        """Flush all buffered simulation records inside one atomic SQLite transaction.

        Returns:
            Observed wall-clock write duration in milliseconds.
        """
        if batch.is_empty:
            return 0.0

        t0 = time.perf_counter()
        event_rows = [
            (
                session_id,
                ev.step,
                ev.timestamp,
                ev.previous_mid_price,
                ev.mid_price,
                ev.price_change,
                ev.volatility,
                ev.drift,
                ev.regime.value,
                len(ev.orders),
            )
            for ev in batch.market_events
        ]
        order_rows = [
            (
                session_id,
                o.order_id,
                o.owner_id,
                o.side.value,
                o.order_type.value,
                str(o.price) if o.price is not None else None,
                o.original_quantity,
                o.remaining_quantity,
                o.filled_quantity,
                o.timestamp,
                o.sequence_number,
                o.status.value,
            )
            for o in batch.orders_by_id.values()
        ]
        trade_rows = [
            (
                session_id,
                rec.trade_id,
                rec.step,
                buy_id,
                sell_id,
                rec.side.value,
                str(rec.execution_price),
                rec.quantity,
                str(rec.mid_price_at_fill),
                str(rec.execution_spread),
                str(rec.fee_paid),
                str(rec.realized_pnl_delta),
                rec.timestamp,
            )
            for rec, buy_id, sell_id in batch.trades
        ]
        inv_rows = [
            (
                session_id,
                s.step,
                s.timestamp,
                str(s.mid_price),
                s.inventory,
                str(s.cash),
                str(s.realized_pnl),
                str(s.unrealized_pnl),
                str(s.total_pnl),
                str(s.equity),
                str(s.gross_exposure),
                str(s.inventory_utilization),
                str(s.cumulative_fees),
            )
            for s in batch.inventory_snapshots
        ]
        risk_rows = [
            (
                session_id,
                r["step"],
                r["timestamp"],
                r["decision"].primary_action.value,
                json.dumps([a.value for a in r["decision"].actions]),
                r["decision"].limit_status.value,
                int(r["decision"].allow_bid),
                int(r["decision"].allow_ask),
                str(r["decision"].spread_multiplier),
                str(r["decision"].size_multiplier),
                int(r["decision"].cancel_existing_quotes),
                int(r["decision"].kill_switch_active),
                str(r["decision"].toxicity_score),
                str(r["quoted_bid"]) if r["quoted_bid"] is not None else None,
                str(r["quoted_ask"]) if r["quoted_ask"] is not None else None,
                str(r["quoted_spread"]) if r["quoted_spread"] is not None else None,
                str(r["reservation_price"]) if r["reservation_price"] is not None else None,
                json.dumps(list(r["decision"].reasons)),
            )
            for r in batch.risk_decisions
        ]

        with self.transaction() as conn:
            if event_rows:
                conn.executemany(
                    """
                    INSERT INTO market_events (
                        session_id, step, timestamp, previous_mid_price, mid_price,
                        price_change, volatility, drift, regime, order_flow_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    event_rows,
                )
            if order_rows:
                conn.executemany(
                    """
                    INSERT INTO orders (
                        session_id, order_id, owner_id, side, order_type, price,
                        original_quantity, remaining_quantity, filled_quantity,
                        timestamp, sequence_number, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, order_id) DO UPDATE SET
                        remaining_quantity = excluded.remaining_quantity,
                        filled_quantity = excluded.filled_quantity,
                        status = excluded.status
                    """,
                    order_rows,
                )
            if trade_rows:
                conn.executemany(
                    """
                    INSERT INTO trades (
                        session_id, trade_id, step, buy_order_id, sell_order_id,
                        side, execution_price, execution_quantity, mid_price_at_fill,
                        execution_spread, fee_paid, realized_pnl_delta, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    trade_rows,
                )
            if inv_rows:
                conn.executemany(
                    """
                    INSERT INTO inventory_snapshots (
                        session_id, step, timestamp, mark_price, inventory, cash,
                        realized_pnl, unrealized_pnl, total_pnl, equity,
                        gross_exposure, inventory_utilization, cumulative_fees
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    inv_rows,
                )
            if risk_rows:
                conn.executemany(
                    """
                    INSERT INTO risk_decisions (
                        session_id, step, timestamp, primary_action, actions_json,
                        limit_status, allow_bid, allow_ask, spread_multiplier,
                        size_multiplier, cancel_existing_quotes, kill_switch_active,
                        toxicity_score, quoted_bid, quoted_ask, quoted_spread,
                        reservation_price, reasons_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    risk_rows,
                )
            if latest_steps_completed is not None:
                conn.execute(
                    """
                    UPDATE simulation_sessions
                    SET steps_completed = ?, updated_at = ?
                    WHERE session_id = ?
                    """,
                    (latest_steps_completed, _utc_now_iso(), session_id),
                )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        batch.clear()
        self._batch_flush_count += 1
        self._last_batch_write_ms = elapsed_ms
        self._total_batch_write_ms += elapsed_ms

        if (
            self._checkpoint_interval > 0
            and self._batch_flush_count % self._checkpoint_interval == 0
        ):
            self.checkpoint("PASSIVE")

        return elapsed_ms

    def save_benchmark_suite(
        self,
        benchmark_id: str,
        suite_result: BenchmarkSuiteResult,
    ) -> None:
        """Persist a full ``BenchmarkSuiteResult`` atomically."""
        cfg = suite_result.config
        summary_payload = {
            "benchmark_id": benchmark_id,
            "zero_fee_assumptions": cfg.fee_rate_bps == Decimal("0"),
            "fee_rate_bps": str(cfg.fee_rate_bps),
            "num_steps_per_run": cfg.num_steps,
            "dt_seconds": cfg.dt_seconds,
            "dev_seeds": list(cfg.dev_seeds),
            "eval_seeds": list(cfg.eval_seeds),
            "aggregates": [agg.model_dump(mode="json") for agg in suite_result.aggregates],
            "paired_comparisons": [
                cmp.model_dump(mode="json") for cmp in suite_result.paired_comparisons
            ],
        }
        run_rows = [
            (
                benchmark_id,
                run.split,
                run.scenario.value,
                run.seed,
                run.strategy_name,
                json.dumps(run.metrics.model_dump(mode="json"), default=_json_default),
                json.dumps(run.latency.model_dump(mode="json"), default=_json_default),
            )
            for run in suite_result.runs
        ]
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO benchmark_results (
                    benchmark_id, created_at, fee_rate_bps, num_steps,
                    dev_seeds_json, eval_seeds_json, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    benchmark_id,
                    _utc_now_iso(),
                    str(cfg.fee_rate_bps),
                    cfg.num_steps,
                    json.dumps(list(cfg.dev_seeds)),
                    json.dumps(list(cfg.eval_seeds)),
                    json.dumps(summary_payload),
                ),
            )
            conn.executemany(
                """
                INSERT INTO benchmark_run_metrics (
                    benchmark_id, split, scenario, seed, strategy_name,
                    metrics_json, latency_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                run_rows,
            )

    def _fetchall_dicts(self, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        """Execute a read-only SELECT query and return rows as plain dicts."""
        conn = self._connect()
        try:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        """Retrieve a single simulation session row or None."""
        rows = self._fetchall_dicts(
            "SELECT * FROM simulation_sessions WHERE session_id = ?",
            (session_id,),
        )
        if not rows:
            return None
        row = rows[0]
        row["config"] = json.loads(row.pop("config_json"))
        return row

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        """List recent simulation sessions joined with headline metrics when available."""
        rows = self._fetchall_dicts(
            """
            SELECT s.*, pm.metrics_json, pm.latency_json
            FROM simulation_sessions s
            LEFT JOIN performance_metrics pm ON s.session_id = pm.session_id
            ORDER BY s.created_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        results: list[dict[str, Any]] = []
        for row in rows:
            row["config"] = json.loads(row.pop("config_json"))
            metrics_raw = row.pop("metrics_json", None)
            latency_raw = row.pop("latency_json", None)
            row["metrics"] = json.loads(metrics_raw) if metrics_raw else None
            row["latency"] = json.loads(latency_raw) if latency_raw else None
            results.append(row)
        return results

    def get_market_events(self, session_id: str, limit: int = 5000) -> list[dict[str, Any]]:
        """Retrieve ordered market events for ``session_id``."""
        return self._fetchall_dicts(
            "SELECT * FROM market_events WHERE session_id = ? ORDER BY step ASC LIMIT ?",
            (session_id, limit),
        )

    def get_orders(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        """Retrieve orders for ``session_id``, optionally filtered by ``owner_id``."""
        if owner_id is not None:
            return self._fetchall_dicts(
                """
                SELECT * FROM orders
                WHERE session_id = ? AND owner_id = ?
                ORDER BY sequence_number DESC LIMIT ?
                """,
                (session_id, owner_id, limit),
            )
        return self._fetchall_dicts(
            "SELECT * FROM orders WHERE session_id = ? ORDER BY sequence_number DESC LIMIT ?",
            (session_id, limit),
        )

    def get_trades(self, session_id: str, limit: int = 2000) -> list[dict[str, Any]]:
        """Retrieve executed trades for ``session_id`` ordered chronologically."""
        return self._fetchall_dicts(
            "SELECT * FROM trades WHERE session_id = ? ORDER BY id ASC LIMIT ?",
            (session_id, limit),
        )

    def get_inventory_snapshots(self, session_id: str, limit: int = 5000) -> list[dict[str, Any]]:
        """Retrieve step-by-step inventory & P&L snapshots for ``session_id``."""
        return self._fetchall_dicts(
            "SELECT * FROM inventory_snapshots WHERE session_id = ? ORDER BY step ASC LIMIT ?",
            (session_id, limit),
        )

    def get_risk_decisions(self, session_id: str, limit: int = 5000) -> list[dict[str, Any]]:
        """Retrieve step-by-step risk decisions for ``session_id``."""
        rows = self._fetchall_dicts(
            "SELECT * FROM risk_decisions WHERE session_id = ? ORDER BY step ASC LIMIT ?",
            (session_id, limit),
        )
        for row in rows:
            row["actions"] = json.loads(row.pop("actions_json"))
            row["reasons"] = json.loads(row.pop("reasons_json"))
            row["allow_bid"] = bool(row["allow_bid"])
            row["allow_ask"] = bool(row["allow_ask"])
            row["cancel_existing_quotes"] = bool(row["cancel_existing_quotes"])
            row["kill_switch_active"] = bool(row["kill_switch_active"])
        return rows

    def get_performance_metrics(self, session_id: str) -> dict[str, Any] | None:
        """Retrieve persisted performance and latency metrics for ``session_id``."""
        rows = self._fetchall_dicts(
            "SELECT * FROM performance_metrics WHERE session_id = ?",
            (session_id,),
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "session_id": row["session_id"],
            "metrics": json.loads(row["metrics_json"]),
            "latency": json.loads(row["latency_json"]),
            "updated_at": row["updated_at"],
        }

    def get_latest_benchmark(self) -> dict[str, Any] | None:
        """Retrieve the most recent persisted benchmark summary."""
        rows = self._fetchall_dicts(
            "SELECT * FROM benchmark_results ORDER BY created_at DESC LIMIT 1"
        )
        if not rows:
            return None
        row = rows[0]
        summary = json.loads(row["summary_json"])
        run_rows = self._fetchall_dicts(
            "SELECT * FROM benchmark_run_metrics WHERE benchmark_id = ? ORDER BY id ASC",
            (row["benchmark_id"],),
        )
        summary["created_at"] = row["created_at"]
        summary["runs"] = [
            {
                "split": r["split"],
                "scenario": r["scenario"],
                "seed": r["seed"],
                "strategy_name": r["strategy_name"],
                "metrics": json.loads(r["metrics_json"]),
                "latency": json.loads(r["latency_json"]),
            }
            for r in run_rows
        ]
        return summary

    def list_benchmarks(self, limit: int = 20) -> list[dict[str, Any]]:
        """List stored benchmark summaries (metadata + aggregate stats)."""
        rows = self._fetchall_dicts(
            "SELECT benchmark_id, created_at, fee_rate_bps, num_steps, summary_json FROM benchmark_results ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        results = []
        for row in rows:
            summary = json.loads(row["summary_json"])
            summary["created_at"] = row["created_at"]
            results.append(summary)
        return results

