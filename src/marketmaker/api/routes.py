"""FastAPI REST service and simulation lifecycle manager for Yubi MarketMaker AI."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from marketmaker.analytics.benchmark import (
    BenchmarkConfig,
    BenchmarkRunner,
    BenchmarkScenario,
    generate_scenario_events,
)
from marketmaker.analytics.metrics import (
    PerformanceMetrics,
    StepRecord,
    TradeMetricRecord,
    compute_performance_metrics,
    summarize_orders,
)
from marketmaker.config import AppConfig, load_config
from marketmaker.database.db import DatabaseError, DatabaseManager, SimulationBatchBuffer
from marketmaker.logging_config import (
    get_correlation_id,
    get_logger,
    reset_correlation_id,
    set_correlation_id,
    setup_logging,
)
from marketmaker.market.models import MarketEvent, MarketState, OrderSide
from marketmaker.orderbook.book import OrderBook
from marketmaker.orderbook.execution import ExecutionEngine
from marketmaker.orderbook.models import OrderBookConfig, OrderBookDepth, Trade
from marketmaker.risk.adverse_selection import AdverseSelectionDetector
from marketmaker.risk.engine import RiskDecisionEngine, build_risk_adjusted_requests
from marketmaker.risk.inventory import InventoryManager
from marketmaker.risk.models import (
    AdverseSelectionConfig,
    AdverseSelectionSnapshot,
    InventoryConfig,
    InventorySnapshot,
    RiskAction,
    RiskDecision,
    RiskDecisionConfig,
)
from marketmaker.strategy.market_maker import (
    FixedSpreadMarketMaker,
    MarketMaker,
    to_execution_requests,
)
from marketmaker.strategy.models import MarketMakingConfig, QuotePair, StrategyMode

logger = get_logger("api.routes")


_CORRELATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _get_process_memory_mb() -> float | None:
    """Return current process RSS memory in MB using OS primitives (no extra deps)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return float(counters.WorkingSetSize) / (1024.0 * 1024.0)
        else:
            import resource

            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            # Linux reports KB, macOS reports bytes.
            divisor = 1024.0 if sys.platform.startswith("linux") else (1024.0 * 1024.0)
            return float(rss) / divisor
    except Exception:
        return None
    return None


class SystemMetricsCollector:
    """Lightweight thread-safe runtime telemetry for API and simulation observability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_at = time.perf_counter()
        self._api_request_count = 0
        self._http_error_count = 0
        self._api_latencies_ms: deque[float] = deque(maxlen=1000)

    def record_request(self, status_code: int, latency_ms: float) -> None:
        with self._lock:
            self._api_request_count += 1
            if status_code >= 400:
                self._http_error_count += 1
            self._api_latencies_ms.append(latency_ms)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            latencies = list(self._api_latencies_ms)
            req_count = self._api_request_count
            err_count = self._http_error_count
            uptime_s = time.perf_counter() - self._started_at

        if latencies:
            arr = np.asarray(latencies, dtype=np.float64)
            avg_ms = float(np.mean(arr))
            p50_ms = float(np.percentile(arr, 50))
            p95_ms = float(np.percentile(arr, 95))
        else:
            avg_ms = p50_ms = p95_ms = 0.0

        return {
            "uptime_seconds": uptime_s,
            "api_request_count": req_count,
            "http_error_count": err_count,
            "api_latency_ms": {
                "avg": avg_ms,
                "p50": p50_ms,
                "p95": p95_ms,
                "sample_count": len(latencies),
            },
            "process_memory_mb": _get_process_memory_mb(),
        }


class SimulationStartRequest(BaseModel):
    """Validated API request payload to configure and start a simulation session."""

    model_config = ConfigDict(frozen=True)

    strategy_name: Literal["adaptive", "fixed_baseline"] = "adaptive"
    scenario: BenchmarkScenario = BenchmarkScenario.NORMAL
    seed: int = Field(default=42, ge=0)
    num_steps: int = Field(default=200, gt=0, le=10000)
    dt_seconds: float = Field(default=1.0, gt=0.0, allow_inf_nan=False)
    initial_price: Decimal = Field(default=Decimal("100.00"), gt=Decimal("0"))
    tick_size: Decimal = Field(default=Decimal("0.01"), gt=Decimal("0"))
    initial_capital: Decimal = Field(default=Decimal("10000.00"), gt=Decimal("0"))
    fee_rate_bps: Decimal = Field(default=Decimal("1.0"), ge=Decimal("0"))
    base_half_spread: Decimal = Field(default=Decimal("0.08"), gt=Decimal("0"))
    quote_size: int = Field(default=10, gt=0, le=1000)
    risk_aversion: Decimal = Field(default=Decimal("0.15"), gt=Decimal("0"))
    volatility_multiplier: Decimal = Field(default=Decimal("0.50"), ge=Decimal("0"))
    max_abs_inventory: int = Field(default=100, gt=0, le=100000)
    max_gross_exposure: Decimal = Field(default=Decimal("15000.00"), gt=Decimal("0"))
    max_loss_limit: Decimal = Field(default=Decimal("1000.00"), gt=Decimal("0"))
    markout_horizon_steps: int = Field(default=4, ge=1, le=100)
    step_delay_ms: float = Field(default=0.0, ge=0.0, le=250.0, allow_inf_nan=False)
    run_in_background: bool = False

    @field_validator(
        "initial_price",
        "tick_size",
        "initial_capital",
        "fee_rate_bps",
        "base_half_spread",
        "risk_aversion",
        "volatility_multiplier",
        "max_gross_exposure",
        "max_loss_limit",
    )
    @classmethod
    def validate_finite_decimals(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError(f"Decimal parameter must be finite, got {value}.")
        return value


class BenchmarkRunRequest(BaseModel):
    """Validated payload for triggering an on-demand benchmark suite run."""

    model_config = ConfigDict(frozen=True)

    num_steps: int = Field(default=150, gt=1, le=2000)
    fee_rate_bps: Decimal = Field(default=Decimal("1.0"), ge=Decimal("0"))
    dev_seeds: tuple[int, ...] = Field(default=(11, 22, 33))
    eval_seeds: tuple[int, ...] = Field(default=(101, 202, 303))


class SimulationLifecycleResponse(BaseModel):
    """Lifecycle status response for start, stop, and status endpoints."""

    model_config = ConfigDict(frozen=True)

    session_id: str | None
    status: str
    strategy_name: str | None = None
    scenario: str | None = None
    seed: int | None = None
    steps_completed: int = 0
    num_steps: int = 0
    progress_pct: float = 0.0
    message: str = ""


class SimulationService:
    """Thread-safe lifecycle coordinator connecting Stages 1–5 and SQLite."""

    def __init__(
        self,
        db: DatabaseManager,
        default_benchmark_json: Path | None = None,
    ) -> None:
        self._db = db
        self._default_benchmark_json = default_benchmark_json or Path(
            "data/benchmark_results/benchmark_summary.json"
        )
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._shutting_down: bool = False

        self._session_id: str | None = None
        self._status: str = "IDLE"
        self._strategy_name: str | None = None
        self._scenario: str | None = None
        self._seed: int | None = None
        self._steps_completed: int = 0
        self._num_steps: int = 0
        self._config_dict: dict[str, Any] = {}

        self._book: OrderBook | None = None
        self._latest_market_state: MarketState | None = None
        self._latest_quote_pair: QuotePair | None = None
        self._latest_baseline_quote_pair: QuotePair | None = None
        self._latest_risk_decision: RiskDecision | None = None
        self._latest_adverse_snapshot: AdverseSelectionSnapshot | None = None
        self._latest_inventory_snapshot: InventorySnapshot | None = None
        self._latest_metrics: PerformanceMetrics | None = None
        self._latest_latency: dict[str, Any] | None = None
        self._last_simulation_duration_s: float = 0.0
        self._last_simulation_steps_per_sec: float = 0.0

    @property
    def db(self) -> DatabaseManager:
        return self._db

    @property
    def is_shutting_down(self) -> bool:
        with self._lock:
            return self._shutting_down

    def get_observability_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active_simulation_status": self._status,
                "active_session_id": self._session_id,
                "steps_completed": self._steps_completed,
                "num_steps": self._num_steps,
                "last_simulation_duration_seconds": self._last_simulation_duration_s,
                "last_simulation_steps_per_second": self._last_simulation_steps_per_sec,
            }

    def shutdown(self) -> None:
        """Gracefully stop any active worker, flush pending writes, and checkpoint WAL."""
        worker: threading.Thread | None = None
        with self._lock:
            self._shutting_down = True
            if self._status == "RUNNING":
                self._stop_event.set()
                worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=10.0)
        self._db.close()

    def get_status(self) -> SimulationLifecycleResponse:
        with self._lock:
            pct = (
                (self._steps_completed / self._num_steps * 100.0)
                if self._num_steps > 0
                else 0.0
            )
            return SimulationLifecycleResponse(
                session_id=self._session_id,
                status=self._status,
                strategy_name=self._strategy_name,
                scenario=self._scenario,
                seed=self._seed,
                steps_completed=self._steps_completed,
                num_steps=self._num_steps,
                progress_pct=pct,
                message=f"Simulation status: {self._status}",
            )

    def start_simulation(self, req: SimulationStartRequest) -> SimulationLifecycleResponse:
        with self._lock:
            if self._shutting_down:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Service is shutting down and cannot accept new simulations.",
                )
            if self._status == "RUNNING":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Simulation {self._session_id} is already RUNNING. Stop it first.",
                )

            session_id = f"sim-{uuid.uuid4().hex[:10]}"
            self._stop_event.clear()
            self._session_id = session_id
            self._status = "RUNNING"
            self._strategy_name = req.strategy_name
            self._scenario = req.scenario.value
            self._seed = req.seed
            self._steps_completed = 0
            self._num_steps = req.num_steps
            self._config_dict = req.model_dump(mode="json")

            self._book = OrderBook(OrderBookConfig(tick_size=req.tick_size))
            self._latest_market_state = None
            self._latest_quote_pair = None
            self._latest_baseline_quote_pair = None
            self._latest_risk_decision = None
            self._latest_adverse_snapshot = None
            self._latest_inventory_snapshot = None
            self._latest_metrics = None
            self._latest_latency = None

            self._db.create_session(
                session_id=session_id,
                status="RUNNING",
                strategy_name=req.strategy_name,
                scenario=req.scenario.value,
                seed=req.seed,
                num_steps=req.num_steps,
                fee_rate_bps=req.fee_rate_bps,
                initial_capital=req.initial_capital,
                config=self._config_dict,
            )

        if req.run_in_background:
            self._worker = threading.Thread(
                target=self._execute_session_loop,
                args=(session_id, req),
                daemon=True,
                name=f"sim-worker-{session_id}",
            )
            self._worker.start()
            return SimulationLifecycleResponse(
                session_id=session_id,
                status="RUNNING",
                strategy_name=req.strategy_name,
                scenario=req.scenario.value,
                seed=req.seed,
                steps_completed=0,
                num_steps=req.num_steps,
                progress_pct=0.0,
                message="Simulation started in background.",
            )

        self._execute_session_loop(session_id, req)
        return self.get_status()

    def stop_simulation(self) -> SimulationLifecycleResponse:
        worker: threading.Thread | None = None
        with self._lock:
            if self._status != "RUNNING":
                return SimulationLifecycleResponse(
                    session_id=self._session_id,
                    status=self._status,
                    strategy_name=self._strategy_name,
                    scenario=self._scenario,
                    seed=self._seed,
                    steps_completed=self._steps_completed,
                    num_steps=self._num_steps,
                    progress_pct=(
                        (self._steps_completed / self._num_steps * 100.0)
                        if self._num_steps > 0
                        else 0.0
                    ),
                    message="No active simulation running.",
                )
            self._stop_event.set()
            worker = self._worker

        if worker is not None and worker.is_alive():
            worker.join(timeout=5.0)

        return self.get_status()

    def _execute_session_loop(self, session_id: str, req: SimulationStartRequest) -> None:
        """Run bounded deterministic steps, persisting events, orders, trades, and metrics."""
        owner_id = "mm_agent"
        bench_cfg = BenchmarkConfig(
            num_steps=req.num_steps,
            dt_seconds=req.dt_seconds,
            initial_price=req.initial_price,
            tick_size=req.tick_size,
            initial_capital=req.initial_capital,
            fee_rate_bps=req.fee_rate_bps,
        )
        events = generate_scenario_events(req.scenario, req.seed, bench_cfg)

        book = self._book if self._book is not None else OrderBook(OrderBookConfig(tick_size=req.tick_size))
        exec_engine = ExecutionEngine(book)
        inv_mgr = InventoryManager(
            InventoryConfig(
                owner_id=owner_id,
                initial_cash=req.initial_capital,
                max_abs_inventory=req.max_abs_inventory,
                max_gross_exposure=req.max_gross_exposure,
                max_loss_limit=req.max_loss_limit,
            )
        )
        as_cfg = AdverseSelectionConfig(markout_horizon_steps=req.markout_horizon_steps)
        as_det = AdverseSelectionDetector(as_cfg, owner_id=owner_id)
        risk_engine = RiskDecisionEngine(RiskDecisionConfig(tick_size=req.tick_size))

        strat_cfg = MarketMakingConfig(
            strategy_mode=(
                StrategyMode.ADAPTIVE
                if req.strategy_name == "adaptive"
                else StrategyMode.FIXED_BASELINE
            ),
            tick_size=req.tick_size,
            quote_size=req.quote_size,
            base_half_spread=req.base_half_spread,
            risk_aversion=req.risk_aversion,
            dt=Decimal(str(req.dt_seconds)),
            volatility_multiplier=req.volatility_multiplier,
        )
        adaptive_mm = MarketMaker(strat_cfg.model_copy(update={"strategy_mode": StrategyMode.ADAPTIVE}))
        baseline_mm = FixedSpreadMarketMaker(strat_cfg)

        step_records: list[StepRecord] = []
        trade_records: list[TradeMetricRecord] = []
        cumulative_fees = Decimal("0")
        quote_seq = 0
        final_status = "COMPLETED"
        batch = SimulationBatchBuffer()
        effective_batch_size = (
            min(self._db.batch_size, 10) if req.run_in_background else self._db.batch_size
        )

        try:
            run_start = time.perf_counter()
            for event in events:
                if self._stop_event.is_set():
                    final_status = "STOPPED"
                    break

                step_t0 = time.perf_counter()
                mark_dec = Decimal(str(event.mid_price))
                state = MarketState(
                    step=event.step,
                    timestamp=event.timestamp,
                    mid_price=event.mid_price,
                    volatility=event.volatility,
                    drift=event.drift,
                    regime=event.regime,
                )

                as_det.observe_market(state.step, mark_dec)
                as_snap = as_det.snapshot()

                new_trade_rows: list[tuple[TradeMetricRecord, str, str]] = []
                touched_orders_map: dict[str, Any] = {}

                def _consume_trades(trades: tuple[Trade, ...]) -> None:
                    nonlocal cumulative_fees
                    for trade in trades:
                        buy_order = book.get_order(trade.buy_order_id)
                        sell_order = book.get_order(trade.sell_order_id)
                        touched_orders_map[buy_order.order_id] = buy_order
                        touched_orders_map[sell_order.order_id] = sell_order

                        prev_realized = inv_mgr.realized_pnl
                        prev_inv = inv_mgr.inventory
                        if not inv_mgr.process_trade(trade, book):
                            continue
                        as_det.record_trade(
                            trade, book, fill_step=state.step, mid_price_at_fill=mark_dec
                        )
                        side = OrderSide.BUY if buy_order.owner_id == owner_id else OrderSide.SELL
                        fee = (
                            trade.execution_price
                            * Decimal(trade.execution_quantity)
                            * req.fee_rate_bps
                        ) / Decimal("10000")
                        cumulative_fees += fee
                        realized_delta = inv_mgr.realized_pnl - prev_realized
                        is_closing = (prev_inv > 0 and side == OrderSide.SELL) or (
                            prev_inv < 0 and side == OrderSide.BUY
                        )
                        exec_spread = Decimal("2") * abs(trade.execution_price - mark_dec)
                        rec = TradeMetricRecord(
                            trade_id=trade.trade_id,
                            step=state.step,
                            timestamp=trade.timestamp,
                            side=side,
                            quantity=trade.execution_quantity,
                            execution_price=trade.execution_price,
                            mid_price_at_fill=mark_dec,
                            execution_spread=exec_spread,
                            fee_paid=fee,
                            realized_pnl_delta=realized_delta,
                            is_closing_trade=is_closing,
                        )
                        trade_records.append(rec)
                        new_trade_rows.append((rec, trade.buy_order_id, trade.sell_order_id))

                for cancelled_order in exec_engine.cancel_owner_orders(owner_id):
                    touched_orders_map[cancelled_order.order_id] = cancelled_order

                baseline_qp = baseline_mm.generate_quotes(state, inv_mgr.inventory)
                adaptive_qp = adaptive_mm.generate_quotes(state, inv_mgr.inventory)

                quoted_bid: Decimal | None = None
                quoted_ask: Decimal | None = None
                quoted_spread: Decimal | None = None

                if req.strategy_name == "adaptive":
                    decision = risk_engine.evaluate(
                        inventory_manager=inv_mgr,
                        mark_price=mark_dec,
                        adverse_snapshot=as_snap,
                        toxicity_warning_threshold=as_cfg.toxicity_warning_threshold,
                        side_pause_threshold=as_cfg.side_pause_threshold,
                        critical_toxicity_threshold=as_cfg.critical_toxicity_threshold,
                    )
                    active_qp = adaptive_qp
                    if not decision.kill_switch_active and not decision.cancel_existing_quotes:
                        quote_seq += 1
                        bid_req, ask_req = build_risk_adjusted_requests(
                            quote_pair=adaptive_qp,
                            decision=decision,
                            owner_id=owner_id,
                            bid_order_id=f"{owner_id}-b-{state.step}-{quote_seq}",
                            ask_order_id=f"{owner_id}-a-{state.step}-{quote_seq}",
                            timestamp=state.timestamp,
                            tick_size=req.tick_size,
                        )
                        quoted_bid = bid_req.price if bid_req is not None else None
                        quoted_ask = ask_req.price if ask_req is not None else None
                        if quoted_bid is not None and quoted_ask is not None:
                            quoted_spread = quoted_ask - quoted_bid
                        for order_req in (bid_req, ask_req):
                            if order_req is not None:
                                res = exec_engine.execute_request(order_req)
                                touched_orders_map[res.order.order_id] = res.order
                                _consume_trades(res.trades)
                else:
                    limit_eval = inv_mgr.evaluate_limits(mark_dec)
                    decision = RiskDecision(
                        primary_action=RiskAction.NORMAL,
                        actions=(RiskAction.NORMAL,),
                        limit_status=limit_eval.status,
                        allow_bid=True,
                        allow_ask=True,
                        max_bid_size=req.quote_size,
                        max_ask_size=req.quote_size,
                        spread_multiplier=Decimal("1"),
                        size_multiplier=Decimal("1"),
                        cancel_existing_quotes=False,
                        kill_switch_active=False,
                        toxicity_score=as_snap.toxicity_score,
                        reasons=limit_eval.reasons,
                    )
                    active_qp = baseline_qp
                    quote_seq += 1
                    bid_req, ask_req = to_execution_requests(
                        quote_pair=baseline_qp,
                        owner_id=owner_id,
                        bid_order_id=f"{owner_id}-b-{state.step}-{quote_seq}",
                        ask_order_id=f"{owner_id}-a-{state.step}-{quote_seq}",
                        timestamp=state.timestamp,
                    )
                    quoted_bid = bid_req.price
                    quoted_ask = ask_req.price
                    quoted_spread = quoted_ask - quoted_bid
                    for order_req in (bid_req, ask_req):
                        res = exec_engine.execute_request(order_req)
                        touched_orders_map[res.order.order_id] = res.order
                        _consume_trades(res.trades)

                for flow_order in event.orders:
                    flow_res = exec_engine.execute_order_flow(flow_order, owner_id="market_flow")
                    touched_orders_map[flow_res.order.order_id] = flow_res.order
                    _consume_trades(flow_res.trades)

                inv_snap = inv_mgr.snapshot(mark_dec)
                net_cash = inv_snap.cash - cumulative_fees
                net_realized = inv_snap.realized_pnl - cumulative_fees
                net_total_pnl = inv_snap.total_pnl - cumulative_fees
                net_equity = inv_snap.equity - cumulative_fees
                step_t1 = time.perf_counter()

                step_rec = StepRecord(
                    step=state.step,
                    timestamp=state.timestamp,
                    regime=state.regime.value,
                    mid_price=mark_dec,
                    cash=net_cash,
                    inventory=inv_snap.inventory,
                    realized_pnl=net_realized,
                    unrealized_pnl=inv_snap.unrealized_pnl,
                    total_pnl=net_total_pnl,
                    equity=net_equity,
                    gross_exposure=inv_snap.gross_exposure,
                    inventory_utilization=inv_snap.inventory_utilization,
                    quoted_bid=quoted_bid,
                    quoted_ask=quoted_ask,
                    quoted_spread=quoted_spread,
                    risk_action=decision.primary_action,
                    limit_status=decision.limit_status,
                    toxicity_score=as_snap.toxicity_score,
                    cumulative_fees=cumulative_fees,
                    step_latency_ms=(step_t1 - step_t0) * 1000.0,
                )
                step_records.append(step_rec)

                # Buffer step telemetry and flush atomically per batch_size.
                batch.add_step(
                    event=event,
                    touched_orders=list(touched_orders_map.values()),
                    new_trades=new_trade_rows,
                    step_record=step_rec,
                    decision=decision,
                    quoted_bid=quoted_bid,
                    quoted_ask=quoted_ask,
                    quoted_spread=quoted_spread,
                    reservation_price=active_qp.reservation_price,
                )
                if batch.step_count >= effective_batch_size:
                    self._db.flush_simulation_batch(
                        session_id, batch, latest_steps_completed=state.step
                    )

                with self._lock:
                    self._steps_completed = state.step
                    self._latest_market_state = state
                    self._latest_quote_pair = adaptive_qp
                    self._latest_baseline_quote_pair = baseline_qp
                    self._latest_risk_decision = decision
                    self._latest_adverse_snapshot = as_det.snapshot()
                    self._latest_inventory_snapshot = inv_snap

                if req.step_delay_ms > 0.0:
                    time.sleep(req.step_delay_ms / 1000.0)

            # Flush all pending buffered records BEFORE reporting COMPLETED or STOPPED.
            self._db.flush_simulation_batch(
                session_id, batch, latest_steps_completed=len(step_records)
            )
            all_agent_orders = [o for o in book.all_orders() if o.owner_id == owner_id]
            total_runtime = max(1e-9, time.perf_counter() - run_start)
            latencies = np.asarray([s.step_latency_ms for s in step_records], dtype=np.float64)
            steps_per_sec = len(step_records) / total_runtime
            latency_dict = {
                "total_runtime_seconds": total_runtime,
                "average_step_latency_ms": float(np.mean(latencies)) if len(latencies) else 0.0,
                "p50_latency_ms": float(np.percentile(latencies, 50)) if len(latencies) else 0.0,
                "p95_latency_ms": float(np.percentile(latencies, 95)) if len(latencies) else 0.0,
                "p99_latency_ms": float(np.percentile(latencies, 99)) if len(latencies) else 0.0,
                "steps_per_second": steps_per_sec,
            }
            metrics = compute_performance_metrics(
                steps=step_records,
                trades=trade_records,
                order_summary=summarize_orders(all_agent_orders),
                markouts=as_det.history,
                initial_capital=req.initial_capital,
                dt_seconds=req.dt_seconds,
                fee_rate_bps=req.fee_rate_bps,
            )
            self._db.upsert_performance_metrics(session_id, metrics, latency_dict)
            self._db.update_session_status(
                session_id, status=final_status, steps_completed=len(step_records)
            )
            with self._lock:
                self._status = final_status
                self._latest_metrics = metrics
                self._latest_latency = latency_dict
                self._last_simulation_duration_s = total_runtime
                self._last_simulation_steps_per_sec = steps_per_sec
        except Exception as exc:
            logger.exception("Simulation session %s failed: %s", session_id, exc)
            # Safely flush any remaining buffered steps before marking FAILED.
            try:
                if not batch.is_empty:
                    self._db.flush_simulation_batch(
                        session_id, batch, latest_steps_completed=len(step_records)
                    )
            except Exception as flush_exc:
                logger.error("Failed flushing partial batch on error: %s", flush_exc)
            try:
                self._db.update_session_status(
                    session_id, status="FAILED", steps_completed=len(step_records)
                )
            except Exception as status_exc:
                logger.error("Failed updating session status to FAILED: %s", status_exc)
            with self._lock:
                self._status = "FAILED"

    def _resolve_session_id(self, session_id: str | None) -> str | None:
        if session_id is not None:
            if self._db.get_session(session_id) is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Session not found: {session_id}",
                )
            return session_id
        with self._lock:
            if self._session_id is not None:
                return self._session_id
        sessions = self._db.list_sessions(limit=1)
        return sessions[0]["session_id"] if sessions else None

    def get_market_state(self, session_id: str | None = None) -> dict[str, Any]:
        resolved_id = self._resolve_session_id(session_id)
        if resolved_id is None:
            return {"has_data": False, "session_id": None, "current": None, "history": []}

        with self._lock:
            is_live_match = resolved_id == self._session_id and self._latest_market_state is not None
            live_state = self._latest_market_state
            adaptive_qp = self._latest_quote_pair
            baseline_qp = self._latest_baseline_quote_pair

        events = self._db.get_market_events(resolved_id, limit=5000)
        current = (
            live_state.model_dump(mode="json")
            if is_live_match and live_state is not None
            else (events[-1] if events else None)
        )
        return {
            "has_data": current is not None,
            "session_id": resolved_id,
            "current": current,
            "adaptive_quote": adaptive_qp.model_dump(mode="json") if is_live_match and adaptive_qp else None,
            "baseline_quote": baseline_qp.model_dump(mode="json") if is_live_match and baseline_qp else None,
            "history": events[-5000:],
        }

    def get_orderbook(self, levels: int = 10) -> dict[str, Any]:
        with self._lock:
            if self._book is None:
                empty = OrderBookDepth()
                return {"has_data": False, "session_id": None, **empty.model_dump(mode="json")}
            depth = self._book.get_depth(levels=levels)
            return {
                "has_data": True,
                "session_id": self._session_id,
                **depth.model_dump(mode="json"),
            }

    def get_orders(
        self,
        session_id: str | None = None,
        owner_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        resolved_id = self._resolve_session_id(session_id)
        if resolved_id is None:
            return {"session_id": None, "orders": []}
        orders = self._db.get_orders(resolved_id, owner_id=owner_id, limit=limit)
        return {"session_id": resolved_id, "orders": orders}

    def get_trades(self, session_id: str | None = None, limit: int = 500) -> dict[str, Any]:
        resolved_id = self._resolve_session_id(session_id)
        if resolved_id is None:
            return {"session_id": None, "trades": []}
        trades = self._db.get_trades(resolved_id, limit=limit)
        return {"session_id": resolved_id, "trades": trades}

    def get_inventory(self, session_id: str | None = None) -> dict[str, Any]:
        resolved_id = self._resolve_session_id(session_id)
        if resolved_id is None:
            return {"has_data": False, "session_id": None, "current": None, "history": []}

        snaps = self._db.get_inventory_snapshots(resolved_id, limit=5000)
        with self._lock:
            live_inv = (
                self._latest_inventory_snapshot.model_dump(mode="json")
                if resolved_id == self._session_id and self._latest_inventory_snapshot is not None
                else None
            )
        current = live_inv or (snaps[-1] if snaps else None)
        return {
            "has_data": current is not None,
            "session_id": resolved_id,
            "current": current,
            "history": snaps,
        }

    def get_risk(self, session_id: str | None = None) -> dict[str, Any]:
        resolved_id = self._resolve_session_id(session_id)
        if resolved_id is None:
            return {
                "has_data": False,
                "session_id": None,
                "current_decision": None,
                "adverse_selection": None,
                "history": [],
            }
        decisions = self._db.get_risk_decisions(resolved_id, limit=5000)
        with self._lock:
            live_dec = (
                self._latest_risk_decision.model_dump(mode="json")
                if resolved_id == self._session_id and self._latest_risk_decision is not None
                else None
            )
            live_as = (
                self._latest_adverse_snapshot.model_dump(mode="json")
                if resolved_id == self._session_id and self._latest_adverse_snapshot is not None
                else None
            )
        current_dec = live_dec or (decisions[-1] if decisions else None)
        return {
            "has_data": current_dec is not None,
            "session_id": resolved_id,
            "current_decision": current_dec,
            "adverse_selection": live_as,
            "history": decisions,
        }

    def get_analytics(self, session_id: str | None = None) -> dict[str, Any]:
        resolved_id = self._resolve_session_id(session_id)
        if resolved_id is None:
            return {"has_data": False, "session_id": None, "metrics": None, "latency": None}

        stored = self._db.get_performance_metrics(resolved_id)
        if stored is not None:
            return {
                "has_data": True,
                "session_id": resolved_id,
                "metrics": stored["metrics"],
                "latency": stored["latency"],
            }
        with self._lock:
            if resolved_id == self._session_id and self._latest_metrics is not None:
                return {
                    "has_data": True,
                    "session_id": resolved_id,
                    "metrics": self._latest_metrics.model_dump(mode="json"),
                    "latency": self._latest_latency,
                }
        return {"has_data": False, "session_id": resolved_id, "metrics": None, "latency": None}

    def get_benchmarks(self) -> dict[str, Any]:
        stored = self._db.get_latest_benchmark()
        if stored is not None:
            return {"available": True, "source": "sqlite", **stored}
        if self._default_benchmark_json.exists():
            payload = json.loads(self._default_benchmark_json.read_text(encoding="utf-8"))
            return {"available": True, "source": "benchmark_summary.json", **payload}
        return {
            "available": False,
            "source": None,
            "aggregates": [],
            "paired_comparisons": [],
            "runs": [],
        }

    def run_benchmark(self, req: BenchmarkRunRequest) -> dict[str, Any]:
        cfg = BenchmarkConfig(
            num_steps=req.num_steps,
            fee_rate_bps=req.fee_rate_bps,
            dev_seeds=req.dev_seeds,
            eval_seeds=req.eval_seeds,
        )
        suite = BenchmarkRunner(cfg).run_all()
        benchmark_id = f"bench-{uuid.uuid4().hex[:10]}"
        self._db.save_benchmark_suite(benchmark_id, suite)
        stored = self._db.get_latest_benchmark()
        assert stored is not None
        return {"available": True, "source": "sqlite", **stored}


def create_app(
    db_path: Path | str | None = None,
    default_benchmark_json: Path | None = None,
    app_config: AppConfig | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application with hardening, observability, and all routes."""
    app_cfg = app_config if app_config is not None else load_config()
    setup_logging(level=app_cfg.logging.level, json_format=app_cfg.logging.json_format)

    sec = app_cfg.security
    db_cfg = app_cfg.database
    is_prod = sec.environment == "production"
    expose_docs = (not is_prod) or sec.enable_docs_in_production

    resolved_db = db_path if db_path is not None else db_cfg.db_path
    db = DatabaseManager(
        resolved_db,
        batch_size=db_cfg.database_batch_size,
        busy_timeout_ms=db_cfg.database_busy_timeout_ms,
        checkpoint_interval=db_cfg.database_checkpoint_interval,
    )
    service = SimulationService(db=db, default_benchmark_json=default_benchmark_json)
    sys_metrics = SystemMetricsCollector()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info(
            "Starting Yubi MarketMaker AI API (env=%s, batch_size=%d)",
            sec.environment,
            db.batch_size,
        )
        yield
        logger.info("Shutting down Yubi MarketMaker AI API gracefully...")
        service.shutdown()

    application = FastAPI(
        title="Yubi MarketMaker AI API",
        version="0.1.0",
        description="Simulation, execution, risk, analytics, and benchmarking API (Problem Statement 3).",
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
        lifespan=lifespan,
    )
    application.state.service = service
    application.state.db = db
    application.state.system_metrics = sys_metrics
    application.state.config = app_cfg

    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(sec.cors_allow_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Correlation-ID"],
        expose_headers=["X-Correlation-ID"],
    )

    @application.middleware("http")
    async def hardening_and_observability_middleware(request: Request, call_next: Any) -> Any:
        incoming_cid = request.headers.get("X-Correlation-ID", "").strip()
        cid = incoming_cid if _CORRELATION_ID_RE.match(incoming_cid) else uuid.uuid4().hex[:12]
        token = set_correlation_id(cid)
        req_t0 = time.perf_counter()

        try:
            content_length = request.headers.get("Content-Length")
            if content_length is not None:
                try:
                    if int(content_length) > sec.max_request_body_bytes:
                        resp = JSONResponse(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            content={
                                "detail": f"Request body exceeds limit ({sec.max_request_body_bytes} bytes).",
                                "correlation_id": cid,
                            },
                        )
                        sys_metrics.record_request(resp.status_code, (time.perf_counter() - req_t0) * 1000.0)
                        resp.headers["X-Correlation-ID"] = cid
                        return resp
                except ValueError:
                    pass

            response = await call_next(request)
            latency_ms = (time.perf_counter() - req_t0) * 1000.0
            sys_metrics.record_request(response.status_code, latency_ms)
            response.headers["X-Correlation-ID"] = cid
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            return response
        except Exception as exc:
            logger.exception("Unhandled server exception: %s", exc)
            latency_ms = (time.perf_counter() - req_t0) * 1000.0
            sys_metrics.record_request(500, latency_ms)
            resp = JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={"detail": "Internal server error", "correlation_id": cid},
            )
            resp.headers["X-Correlation-ID"] = cid
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["X-Frame-Options"] = "DENY"
            return resp
        finally:
            reset_correlation_id(token)

    @application.exception_handler(sqlite3.Error)
    @application.exception_handler(DatabaseError)
    def handle_database_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Database connectivity/operation failure: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "detail": "Database connectivity error",
                "correlation_id": get_correlation_id(),
            },
        )

    @application.api_route("/health", methods=["GET", "HEAD"])
    def health() -> JSONResponse:
        try:
            db.ping()
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={
                    "status": "ok",
                    "service": "yubi-marketmaker-ai",
                    "database": "connected",
                    "simulation_only": True,
                },
            )
        except Exception as exc:
            logger.error("Healthcheck DB ping failed: %s", exc)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "status": "degraded",
                    "service": "yubi-marketmaker-ai",
                    "database": "disconnected",
                    "simulation_only": True,
                },
            )

    @application.api_route("/ready", methods=["GET", "HEAD"])
    def ready() -> JSONResponse:
        sim_status = service.get_status()
        shutting_down = service.is_shutting_down
        try:
            db.ping()
            db_ok = True
        except Exception:
            db_ok = False

        ready_to_start = db_ok and (not shutting_down) and sim_status.status != "RUNNING"
        http_code = (
            status.HTTP_200_OK if (db_ok and not shutting_down) else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        return JSONResponse(
            status_code=http_code,
            content={
                "alive": True,
                "database": "connected" if db_ok else "disconnected",
                "ready_for_simulation": ready_to_start,
                "shutting_down": shutting_down,
                "simulation_status": sim_status.status,
            },
        )

    @application.get("/api/status")
    def api_status() -> dict[str, Any]:
        sim_status = service.get_status()
        sessions = db.list_sessions(limit=100)
        db_name = ":memory:" if db.db_path == ":memory:" else Path(db.db_path).name
        return {
            "service": "yubi-marketmaker-ai",
            "environment": sec.environment,
            "simulation_only": True,
            "database_name": db_name,
            "persisted_sessions": len(sessions),
            "simulation": sim_status.model_dump(mode="json"),
        }

    @application.get("/api/config")
    def api_config() -> dict[str, Any]:
        sim_defaults = SimulationStartRequest().model_dump(mode="json")
        bench_defaults = BenchmarkRunRequest().model_dump(mode="json")
        return {
            "service": "yubi-marketmaker-ai",
            "environment": sec.environment,
            "simulation_only": True,
            "strategies": [
                {"id": "adaptive", "label": "Adaptive (Avellaneda-Stoikov + Risk)"},
                {"id": "fixed_baseline", "label": "Fixed-Spread Baseline"},
            ],
            "scenarios": [scenario.value for scenario in BenchmarkScenario],
            "simulation_defaults": sim_defaults,
            "benchmark_defaults": bench_defaults,
            "limits": {
                "min_num_steps": 1,
                "max_num_steps": 10000,
                "min_bench_steps": 2,
                "max_bench_steps": 2000,
                "max_quote_size": 1000,
                "max_abs_inventory": 100000,
                "max_step_delay_ms": 250.0,
            },
        }

    @application.get("/api/system/metrics")
    def system_metrics() -> dict[str, Any]:
        return {
            "service": "yubi-marketmaker-ai",
            "environment": sec.environment,
            "api": sys_metrics.snapshot(),
            "simulation": service.get_observability_snapshot(),
            "database": db.get_db_metrics(),
        }

    @application.post("/api/simulation/start", response_model=SimulationLifecycleResponse)
    def start_simulation(req: SimulationStartRequest) -> SimulationLifecycleResponse:
        return service.start_simulation(req)

    @application.post("/api/simulation/stop", response_model=SimulationLifecycleResponse)
    def stop_simulation() -> SimulationLifecycleResponse:
        return service.stop_simulation()

    @application.get("/api/simulation/status", response_model=SimulationLifecycleResponse)
    def simulation_status() -> SimulationLifecycleResponse:
        return service.get_status()

    @application.get("/api/market/state")
    def market_state(session_id: str | None = Query(default=None)) -> dict[str, Any]:
        return service.get_market_state(session_id=session_id)

    @application.get("/api/orderbook")
    def orderbook(levels: int = Query(default=10, gt=0, le=50)) -> dict[str, Any]:
        return service.get_orderbook(levels=levels)

    @application.get("/api/orders")
    def orders(
        session_id: str | None = Query(default=None),
        owner_id: str | None = Query(default=None),
        limit: int = Query(default=200, gt=0, le=5000),
    ) -> dict[str, Any]:
        return service.get_orders(session_id=session_id, owner_id=owner_id, limit=limit)

    @application.get("/api/trades")
    def trades(
        session_id: str | None = Query(default=None),
        limit: int = Query(default=500, gt=0, le=5000),
    ) -> dict[str, Any]:
        return service.get_trades(session_id=session_id, limit=limit)

    @application.get("/api/inventory")
    def inventory(session_id: str | None = Query(default=None)) -> dict[str, Any]:
        return service.get_inventory(session_id=session_id)

    @application.get("/api/risk")
    def risk(session_id: str | None = Query(default=None)) -> dict[str, Any]:
        return service.get_risk(session_id=session_id)

    @application.get("/api/analytics")
    def analytics(session_id: str | None = Query(default=None)) -> dict[str, Any]:
        return service.get_analytics(session_id=session_id)

    @application.get("/api/benchmarks")
    def benchmarks() -> dict[str, Any]:
        return service.get_benchmarks()

    @application.post("/api/benchmarks/run")
    def run_benchmarks(req: BenchmarkRunRequest) -> dict[str, Any]:
        return service.run_benchmark(req)

    @application.get("/api/sessions")
    def list_sessions(limit: int = Query(default=50, gt=0, le=500)) -> dict[str, Any]:
        return {"sessions": db.list_sessions(limit=limit)}

    @application.get("/api/sessions/{session_id}")
    def get_session(session_id: str) -> dict[str, Any]:
        session = db.get_session(session_id)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session not found: {session_id}",
            )
        return {
            "session": session,
            "performance": db.get_performance_metrics(session_id),
            "inventory_snapshots": db.get_inventory_snapshots(session_id),
            "risk_decisions": db.get_risk_decisions(session_id),
            "orders": db.get_orders(session_id),
            "trades": db.get_trades(session_id),
            "market_events": db.get_market_events(session_id),
        }

    static_dir_raw = os.environ.get("MM_STATIC_DIR", "").strip()
    if static_dir_raw:
        static_root = Path(static_dir_raw).resolve()
        index_file = static_root / "index.html"
        if static_root.is_dir() and index_file.is_file():
            assets_dir = static_root / "assets"
            if assets_dir.is_dir():
                application.mount(
                    "/assets",
                    StaticFiles(directory=str(assets_dir)),
                    name="frontend-assets",
                )

            def _serve_spa(full_path: str = "") -> FileResponse:
                rel = full_path.lstrip("/")
                if rel == "api" or rel.startswith("api/"):
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Not Found",
                    )
                if rel:
                    candidate = (static_root / rel).resolve()
                    if (
                        candidate == static_root or static_root in candidate.parents
                    ) and candidate.is_file():
                        return FileResponse(candidate)
                return FileResponse(index_file)

            @application.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
            def serve_frontend_root() -> FileResponse:
                return _serve_spa("")

            @application.api_route(
                "/{full_path:path}",
                methods=["GET", "HEAD"],
                include_in_schema=False,
            )
            def serve_frontend_spa(full_path: str) -> FileResponse:
                return _serve_spa(full_path)

    return application


app = create_app()
