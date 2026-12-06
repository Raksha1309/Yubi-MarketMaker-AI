# Submission Report — VIT X Yubi Engineering Campus Challenge

**Problem Number & Title:** Problem 3 – Adversarial Market-Making Agent  
**Candidate Name:** Raksha Ojha  
**Institution & Roll Identifier:** VIT Bhopal University | 23BAI11089  
**GitHub Repository Link:** https://github.com/Raksha1309/Yubi-MarketMaker-AI  
**Live Application URL:** https://yubi-marketmaker-ai-178a.onrender.com  
**Mode:** Simulation & Quantitative Research Platform (Non-Live)

## 1. Problem Definition
Automated market makers quote continuous bid/ask prices to earn spread capture while supplying liquidity. Under adversarial flow, naive fixed-spread quoters suffer **inventory risk** (directional drift or imbalanced flow accumulates net exposure causing mark-to-market losses) and **adverse selection from toxic order flow** (informed traders sweep stale quotes ahead of price moves). A resilient agent requires inventory- and volatility-adaptive quoting paired with real-time pre-trade risk controls without look-ahead bias.

## 2. Solution Approach with Use Case
Users configure runs (`strategy_name`, `scenario`, `seed`, `num_steps`, spread/risk ceilings) via React (`POST /api/simulation/start`) or CLI. Each step, `MarketSimulator` emits a `MarketEvent`, `AdverseSelectionDetector` finalizes matured historical markouts, `RiskDecisionEngine` checks limits and toxicity, and `MarketMaker` (`adaptive` vs. `fixed_baseline`) submits risk-clamped quotes to `ExecutionEngine`/`OrderBook` before exogenous orders match. Telemetry persists in batched SQLite transactions and streams to React. Discrete-step simulation trades sub-millisecond queue competition for deterministic auditability.

## 3. User Interface Design
The primary UI (`frontend/`) is a **React 18 + Vite** dark glassmorphism terminal with a pinned collapsible sidebar, live FastAPI polling with exponential-backoff recovery, skeletons, and `ErrorBoundary` isolation. Six views present simulation controls and equity/quote charts (**Overview**), Order Book depth and order/trade logs (**Order Book & Quotes**), kill-switch and toxicity monitors (**Risk & Toxicity**), drawdowns and `/api/system/metrics` telemetry (**Analytics & P&L**), OOS statistics (**Benchmarks**), and SQLite archives (**Session History**).

## 4. System Architecture & Technical Approach
`MarketDataGenerator` generates seeded Brownian prices ($P_{t+1}=\max(P_{\min}, P_t+\mu\Delta t+\sigma\sqrt{\Delta t}\varepsilon_t)$), 3-state Markov regimes, and Poisson orders. `OrderBook` stores sorted price levels (`bisect`) with FIFO `deque` queues; `ExecutionEngine` guarantees atomic fills and Self-Trade Prevention. Adaptive quoting uses `Decimal` Avellaneda–Stoikov formulas ($R_t=M_t-\gamma I_t\sigma_t^2 T$, $H_t=H_0+c\sigma_t\sqrt{\Delta t}$) rounded via `ROUND_FLOOR`/`ROUND_CEILING`. `AdverseSelectionDetector` defers markout scoring ($\text{sign}\cdot(M_t-M_{t_f})$) by `markout_horizon_steps=4` into an EWMA ($\alpha=0.30$). `RiskDecisionEngine` enforces spread widening (`1.5x`/`2.5x`), size cutting (`0.5x`), side pausing, quote cancellation, and a latched `LOSS_LIMIT` kill switch, persisting via SQLite and FastAPI (`routes.py`).

## 5. Invariants, Concurrency & Edge Conditions
Verified across **72 Pytest** and **10 Vitest** tests: non-crossed price-time matching (`best_bid < best_ask`), atomic rollback on `OrderBook`/SQLite failures, `order_id`/`trade_id` deduplication, pre-trade clamping keeping $\lvert I_t \rvert \le q_{\max}$, latched kill-switch cancellation on loss breach, deterministic seeded replay, safe `None`/`0` handling on empty or zero-variance inputs, `NaN`/`Infinity` rejection, `HTTP 409` concurrent simulation protection, `HTTP 503` on database failure or shutdown (`/ready`), `HTTP 413` payload limits, and stress tests across shocks and all five regimes.

## 6. Empirical Benchmarks & Performance Metrics
Stage 5 (`scripts/run_benchmark.py`) tests 5 scenarios across development (`11,22,33,44,55`) and OOS (`101,202,303,404,505`) seeds (**10 seeds/scenario, 100 runs, 300 steps/run, 1.0 bps fee, USD 10,000 capital**) with 95% paired Student-$t$ CIs ($\text{df}=4$):

|OOS Scenario|Adaptive (USD)|Baseline (USD)|Paired Diff [95% CI]|Sharpe|Worst DD|Fill|
|---|---:|---:|---|---:|---:|---:|
|NORMAL|+164.00|+334.47|-170.47 [-447.71, +106.76]|0.0716|4.05%|74.5%|
|TRENDING|+1,626.72|-1,674.00|**+3,300.72** [+1,745.75, +4,855.69]|0.3255|1.06%|80.8%|
|HIGH_VOLATILITY|+511.41|+441.30|+70.12 [-790.70, +930.93]|0.0358|18.02%|96.6%|
|TOXIC_ORDER_FLOW|+301.29|-1,467.57|**+1,768.85** [+545.46, +2,992.25]|0.0439|2.57%|50.2%|
|STRESS_MARKET|+829.91|+2,084.77|-1,254.86 [-3,363.43, +853.70]|0.0259|36.56%|94.4%|

With $n=5$ OOS seeds, adaptive wins 5/5 in `TRENDING` and `TOXIC_ORDER_FLOW`, while tight fixed spreads earn higher mean P&L in calm/mean-reverting `NORMAL`/`STRESS_MARKET` runs. Pure throughput reaches **1,845–5,654 steps/s** (`P50 < 0.6ms`). With SQLite persistence (`scripts/benchmark_stage8.py`, `tracemalloc` active), batched WAL (`batch=50`) sped up 10,000 steps **4.93x** (`147.83s → 30.01s`, `333.18 steps/s`, `121.44 MB` peak).

## 7. Trade-Off Analysis & Scalability Limits
Batched WAL writes (`batch_size=50`) cut commit overhead, yet limits remain: single-writer SQLite lock, single-process `OrderBook`, single concurrent simulation slot, simplified discrete arrivals, and HTTP polling. At 10× scale, SQLite write contention, Python `Decimal` loops, and JSON serialization become bottlenecks—remediated via PostgreSQL/TimescaleDB partitioning, distributed workers, Cython/Rust matching kernels, and WebSockets.

## 8. AI Assistance Audit Log
- **Tools Used:** Antigravity AI engineering assistant with `pytest` and `vitest` verification.
- **Verified Flaw & Fix:** In `src/marketmaker/database/db.py`, AI-generated `initialize_schema()` originally executed `PRAGMA journal_mode = WAL;` inside `with self.transaction() as conn:`. SQLite forbids switching journal modes inside an active `BEGIN` transaction, raising `sqlite3.OperationalError: cannot change into wal mode from within a transaction` across 13 DB/API tests via `pytest`. Moving the pragma onto an autocommit connection before the schema transaction resolved it, confirmed by all **72 tests** passing.
