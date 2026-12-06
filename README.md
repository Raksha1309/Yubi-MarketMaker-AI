# Yubi MarketMaker AI

**VIT X Yubi Engineering Campus Challenge — Problem Statement 3: Adversarial Market-Making Agent**

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.111.0-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 18](https://img.shields.io/badge/React-18.3.1-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![SQLite WAL](https://img.shields.io/badge/SQLite-WAL%20Batched-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Backend Tests](https://img.shields.io/badge/Pytest-74%20Passing-10B981)](tests/)
[![Frontend Tests](https://img.shields.io/badge/Vitest-10%20Passing-10B981)](frontend/src/__tests__/)
[![Docker](https://img.shields.io/badge/Docker-Compose%20Ready-2496ED?logo=docker&logoColor=white)](docker-compose.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-46E3B7?logo=render&logoColor=black)](https://yubi-marketmaker-ai-178a.onrender.com)
[![CI & GHCR](https://github.com/Raksha1309/Yubi-MarketMaker-AI/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/Raksha1309/Yubi-MarketMaker-AI/actions/workflows/docker-publish.yml)

**Live Interactive Terminal:** **[https://yubi-marketmaker-ai-178a.onrender.com](https://yubi-marketmaker-ai-178a.onrender.com)** *(single-URL cloud deployment serving the full React + FastAPI platform; free-tier instances may take ~50s on cold start)*

**Yubi MarketMaker AI** is a deterministic, adversarial market-making simulator and quantitative research terminal. It pairs an inventory- and volatility-aware Avellaneda–Stoikov quoting agent with delayed post-trade markout toxicity detection, strict pre-trade risk guardrails, batched WAL SQLite persistence, a hardened FastAPI service, and a React + Vite + Plotly dark glassmorphism dashboard.

> **Simulation Notice:** This software is strictly a research and engineering simulation platform. It does **not** connect to real exchanges, submit live financial orders, or handle real capital.

---

## B. Project Overview

Market makers continuously quote two-sided liquidity (a **bid** to buy and an **ask** to sell) to capture the bid-ask spread. In adversarial markets, naive fixed-spread market makers suffer from two compounding failure modes:

1. **Inventory Risk:** Persistent one-sided order flow or directional price drift accumulates net long or short exposure, causing mark-to-market losses that overwhelm spread capture.
2. **Adverse Selection (Toxic Order Flow):** Informed participants predict short-term price innovations and aggressively sweep stale resting quotes just before the mid-price moves against the liquidity provider.

**Yubi MarketMaker AI** addresses both risks without look-ahead leakage:

| Dimension | `FixedSpreadMarketMaker` (`fixed_baseline`) | `MarketMaker` + Risk Controls (`adaptive`) |
| --- | --- | --- |
| **Reservation Price** | Symmetric around mid-price ($R_t = M_t$) | Inventory-skewed Avellaneda–Stoikov reservation price |
| **Spread Calculation** | Constant half-spread ($H_0$) | Volatility-scaled ($H_0 + c\sigma_t\sqrt{\Delta t}$) $\times$ risk multipliers |
| **Flow Toxicity Defense** | None | Delayed post-trade markout EWMA + side-specific pauses / quote cancellation |
| **Risk Guardrails** | Benchmark baseline only | Pre-trade headroom clamping, gross exposure limits, latched loss kill switch |

---

## C. Key Features

### Implemented Functionality
- **Discrete-Time Market Simulator (`market/`):** Reproducible NumPy RNG streams (`default_rng`) generating stochastic Brownian mid-prices, 3-state Markov regime transitions (`NORMAL`, `TRENDING`, `HIGH_VOLATILITY`), and Poisson/Bernoulli incoming order flow.
- **Limit Order Book & Execution Engine (`orderbook/`):** Exact price-time priority (FIFO queues per price level), `Decimal` tick alignment, non-crossed resting book invariants, partial fills, and Self-Trade Prevention (STP).
- **Adaptive & Baseline Quoting (`strategy/`):** Pure `Decimal` implementations of Avellaneda–Stoikov inventory skew, volatility-adjusted half-spreads, `ROUND_FLOOR`/`ROUND_CEILING` tick rounding, and fixed-spread baseline quoting.
- **Inventory & Cost-Basis Accounting (`risk/inventory.py`):** Exact weighted-average entry price tracking, realized/unrealized P&L decomposition, position flips through zero, `trade_id` deduplication, and pre-trade size headroom calculation.
- **No-Look-Ahead Adverse Selection Detector (`risk/adverse_selection.py`):** Queues fills and evaluates directional markouts only after `markout_horizon_steps` (default `4`), computing rolling adverse frequency, EWMA markout, sustained-toxicity streaks, and side-specific toxicity scores $[0, 1]$.
- **Risk Decision Engine (`risk/engine.py`):** Precedence-ordered actions (`KILL_SWITCH` > `CANCEL_QUOTES` > `PAUSE_BUY`/`PAUSE_SELL` > `WIDEN_SPREAD`/`REDUCE_QUOTE_SIZE` > `NORMAL`) with decision reasons persisted per step.
- **Quantitative Analytics & Multi-Scenario Benchmarking (`analytics/`):** Exact `Decimal` equity/P&L accounting, per-step Sharpe ratio, maximum drawdown, closing-trade win rate, fill rates, adverse markouts, 100-run paired benchmarking across 5 scenarios, and 95% Student-$t$ confidence intervals.
- **Batched WAL SQLite Persistence (`database/db.py`):** Foreign-key enforced schema, duplicate protection, thread-safe write lock, atomic multi-step batch flushing (`SimulationBatchBuffer`), WAL checkpointing, and transaction failure telemetry.
- **Hardened FastAPI Backend (`api/routes.py`):** Lifecycle controls, `/health` & `/ready` probes, `/api/system/metrics`, correlation IDs, CORS allowlisting, `413` body-size enforcement, security headers, and production OpenAPI hiding.
- **Interactive React + Vite Terminal (`frontend/`):** Six routed views with a pinned non-scrolling collapsible sidebar, Plotly charts, exponential-backoff reconnect polling, loading skeletons, ErrorBoundary recovery, and CSV exports.
- **Containerized Packaging (`Dockerfile`, `docker-compose.yml`):** Multi-stage Nginx + React frontend container and non-root production backend container with persistent SQLite volumes.

### Future Enhancements (Not Implemented)
- Multi-instrument / cross-asset correlation and multi-level queue-position modeling.
- Concurrent multi-tenant simulation workers with Postgres/Timescale storage.
- Live WebSocket push streaming replacing HTTP polling.

---

## D. System Architecture

In actual runtime order inside `RiskManagedAgentCoordinator` (`src/marketmaker/risk/engine.py`) and `SimulationService` (`src/marketmaker/api/routes.py`):

```mermaid
flowchart LR
    MS[MarketSimulator / Scenario Generator] -->|MarketEvent + OrderFlow| AS[AdverseSelectionDetector.observe_market]
    AS -->|Matured Markout Snapshot| RDE[RiskDecisionEngine]
    IM[InventoryManager] -->|Limits & Headroom| RDE
    MM[MarketMaker: Adaptive / Baseline] -->|Raw QuotePair| RDE
    RDE -->|RiskDecision + Clamped Quotes| EE[ExecutionEngine & OrderBook]
    MS -->|Exogenous Market Orders| EE
    EE -->|Trades| IM
    EE -->|New Fills| AS
    IM --> AN[Analytics: metrics.py & benchmark.py]
    AS --> AN
    RDE --> AN
    AN --> DB[(SQLite WAL: DatabaseManager)]
    DB --> API[FastAPI Backend: routes.py]
    API -->|REST / Polling| UI[React + Vite + Plotly Dashboard]
```

### Component Responsibilities
- **`market/`**: Advances discrete simulation clocks, transitions market regimes, simulates Brownian mid-prices, and emits incoming market order bursts without reading strategy or book state.
- **`orderbook/`**: Maintains resting bids/asks in sorted price levels with FIFO queues, validates tick alignment, enforces STP, and executes atomic fills with snapshot rollback on error.
- **`strategy/`**: Consumes public `MarketState` and current signed inventory `I` to output tick-rounded `QuotePair` proposals.
- **`risk/`**: Tracks `Decimal` cash, cost basis, exposure, and limits (`InventoryManager`), scores delayed post-trade flow toxicity (`AdverseSelectionDetector`), and enforces quote clamping/pausing/kill-switch controls (`RiskDecisionEngine`).
- **`analytics/`**: Aggregates `StepRecord` and `TradeMetricRecord` series into `PerformanceMetrics`, and orchestrates deterministic Baseline vs. Adaptive benchmarks across 5 market scenarios and 10 seeds.
- **`database/`**: Persists sessions, market events, order lifecycles, trades, inventory snapshots, risk decisions, metrics, and benchmarks into WAL-tuned SQLite using batched transactions.
- **`api/` & `frontend/`**: Coordinates synchronous or background simulations, collects runtime metrics, enforces HTTP hardening, and renders interactive visualizations in React + Plotly.

---

## E. Technology Stack

| Layer | Technology & Verified Version | Role |
| --- | --- | --- |
| **Runtime** | Python `3.11.0` (`>=3.11,<3.12`) | Core engine, analytics, and API service |
| **Math & Data** | `numpy==1.26.4`, `pandas==2.2.2`, `decimal` | Seeded stochastic simulation, vectorized percentiles, exact financial accounting |
| **API & Config** | `fastapi==0.111.0`, `uvicorn==0.30.1`, `pydantic==2.7.4`, `pydantic-settings==2.3.4`, `pyyaml==6.0.1`, `python-dotenv==1.0.1` | REST endpoints, schema validation, env/YAML settings |
| **Persistence** | SQLite 3 (stdlib `sqlite3`, WAL mode) | Batched relational storage with foreign keys & checkpointing |
| **Frontend** | React `^18.3.1`, Vite `^5.4.11`, JavaScript (ES modules), `react-router-dom ^6.28.0`, `axios ^1.7.9`, `plotly.js ^2.35.3`, `react-plotly.js ^2.6.0`, `lucide-react ^0.460.0` | Dark glassmorphism dashboard, interactive charts, API polling |
| **Charts & Legacy UI** | `plotly==5.22.0`, `streamlit==1.36.0`, `pyarrow==16.1.0` | Offline HTML benchmark report generation (`scripts/generate_benchmark_report.py`); legacy Streamlit script retained in `dashboard/app.py` |
| **Testing** | `pytest==8.2.2`, `httpx==0.27.0`, `vitest==2.1.8`, `@testing-library/react@^16.1.0`, `jsdom@^25.0.1` | 73 Python tests (unit, invariant, stress, integration, API) + 10 React tests |
| **Containerization** | Docker & Docker Compose (`python:3.11-slim`, `node:20-alpine`, `nginx:1.27-alpine`) | Non-root backend container & Nginx SPA + reverse proxy frontend |

---

## F. Repository Structure

```text
yubi-marketmaker-ai/
├── README.md
├── SUBMISSION.md
├── Dockerfile                         # Production non-root FastAPI backend image
├── docker-compose.yml                 # Backend + Frontend Compose orchestration with persistent volumes
├── pyproject.toml                     # Build metadata, pinned deps & pytest configuration
├── requirements.txt                   # Full dev + test + reporting Python dependencies
├── requirements-prod.txt              # Runtime-only pinned production backend dependencies
├── .github/workflows/                 # CI test & GHCR Docker publish workflow
├── .dockerignore
├── .env.production.example
├── config/
│   └── default.yaml                   # Default strategy, risk, logging, DB batching & security config
├── docs/assets/                       # Vector SVG benchmark & persistence charts for README
├── src/marketmaker/
│   ├── config.py                      # Pydantic v2 AppConfig (YAML + MM_* env overrides)
│   ├── logging_config.py              # Text/JSON logger with correlation ID ContextVar filter
│   ├── market/                        # simulator.py, data_generator.py, models.py
│   ├── orderbook/                     # book.py, execution.py, models.py
│   ├── strategy/                      # market_maker.py, quoting.py, models.py
│   ├── risk/                          # inventory.py, adverse_selection.py, engine.py, models.py
│   ├── analytics/                     # metrics.py, benchmark.py
│   ├── database/                      # db.py (DatabaseManager, SimulationBatchBuffer)
│   └── api/                           # routes.py (FastAPI app, SimulationService, metrics middleware)
├── scripts/
│   ├── run_market_simulation.py       # Stage 1 market simulation CLI
│   ├── run_benchmark.py               # Stage 5 100-run Baseline vs. Adaptive benchmark CLI
│   ├── generate_benchmark_report.py   # Offline Plotly HTML chart exporter
│   └── benchmark_stage8.py            # Unbatched vs. batched SQLite persistence benchmark
├── frontend/
│   ├── Dockerfile                     # Multi-stage Node build -> Nginx runtime
│   ├── nginx.conf                     # SPA fallback + /api/, /health, /ready proxy
│   ├── package.json
│   ├── vite.config.js                 # Dev proxy + Vitest configuration
│   └── src/
│       ├── App.jsx
│       ├── context/SimulationContext.jsx
│       ├── services/api.js
│       ├── components/                # Sidebar.jsx, Header.jsx, ErrorBoundary.jsx, Skeleton.jsx
│       ├── pages/                     # Overview, OrderBookPage, RiskPage, AnalyticsPage, BenchmarksPage, SessionsPage
│       ├── styles/                    # global.css, dashboard.css, components.css
│       └── __tests__/                 # api.test.js, SimulationContext.test.jsx, DashboardPages.test.jsx
├── tests/
│   ├── unit/                          # Module tests (strategy, book, execution, risk, analytics, API, DB)
│   ├── invariants/                    # Book, inventory, risk & benchmark conservation invariants
│   ├── integration/                   # Full pipeline & Stage 8 production hardening tests
│   ├── api/                           # API validation, background lifecycle, DB outage tests
│   └── stress/                        # All 5 scenarios, shocks, limit breaches & kill switch tests
├── dashboard/                         # Legacy Streamlit UI retained for Stage 6 reference (app.py)
└── data/benchmark_results/            # Observed JSON/CSV benchmark outputs & HTML charts
```

---

## G. Mathematical and Trading Methodology

All monetary values use Python `Decimal` arithmetic (`quoting.py`, `inventory.py`, `adverse_selection.py`, `metrics.py`).

### 1. Exogenous Market Price Dynamics (`data_generator.py`)
At each discrete time step $\Delta t$ (`dt = 1.0`), the simulated mid-price updates via discrete Brownian dynamics floored at `min_price`:

$$
P_{t+1} = \max\left(P_{\min},\; P_t + \mu_r \Delta t + \sigma_r \sqrt{\Delta t}\,\varepsilon_t\right), \quad \varepsilon_t \sim \mathcal{N}(0,1)
$$

### 2. Quoting Formulas (`strategy/quoting.py`)
For current mid-price $M_t$, volatility $\sigma_t$, and signed inventory $I_t$:

- **Reservation Price & Inventory Skew (Adaptive):** (Default parameters: $\gamma = 0.15$, $T = 1.0$, $\Delta t = 1.0$.)

$$
R_t = M_t - \gamma \, I_t \, \sigma_t^2 \, T, \qquad \text{skew}_t = R_t - M_t = -\gamma \, I_t \, \sigma_t^2 \, T
$$

- **Adaptive Half-Spread:** (Default `base_half_spread` $H_0 = 0.08$, `volatility_multiplier` $c = 0.50$.)

$$
H_t = H_0 + c \, \sigma_t \sqrt{\Delta t}
$$

- **Fixed Baseline Strategy:** $R_t = M_t$, $\text{skew}_t = 0$, $H_t = H_0$.
- **Tick-Aligned Bid & Ask Quotes** (with risk `spread_multiplier` $m_s \ge 1$ applied to $H_t$ inside `RiskManagedAgentCoordinator` and tick size $\tau = 0.01$):

$$
\text{bid}_t = \max\left(\tau,\; \left\lfloor \frac{R_t - m_s H_t}{\tau} \right\rfloor \tau\right), \qquad \text{ask}_t = \max\left(\text{bid}_t + \tau,\; \left\lceil \frac{R_t + m_s H_t}{\tau} \right\rceil \tau\right)
$$

### 3. Cost-Basis Accounting, Fees, and Portfolio P&L (`inventory.py`, `routes.py`, `benchmark.py`)
- **Weighted-Average Entry Cost:** Increasing an existing long or short position updates the average entry price ($\bar{P}_{\text{entry}}$) by quantity-weighted cost; flipping through zero realizes the closed slice and resets the entry cost to the execution price on the residual:

$$
\Delta \text{PnL}_{\text{realized}} = (P_{\text{exec}} - \bar{P}_{\text{entry}}) \cdot Q_{\text{closed}} \;\;(\text{long reduction}), \qquad \Delta \text{PnL}_{\text{realized}} = (\bar{P}_{\text{entry}} - P_{\text{exec}}) \cdot Q_{\text{closed}} \;\;(\text{short reduction})
$$

- **Unrealized P&L & Gross Exposure:**

$$
\text{PnL}_{\text{unrealized}, t} = (M_t - \bar{P}_{\text{entry}}) \, I_t, \qquad \text{GrossExposure}_t = \lvert I_t \rvert \cdot M_t
$$

- **Transaction Fees & Net Equity:** Every fill incurs a transaction fee scaled by `fee_rate_bps` (default `1.0 bps`). Net step cash, realized P&L, total P&L, and equity subtract cumulative fees (`cumulative_fees`):

$$
\text{fee}_k = \frac{P_{\text{exec},k} \cdot Q_k \cdot r_{\text{bps}}}{10000}
$$

### 4. Performance, Risk & Execution Analytics (`analytics/metrics.py`)
- **Step Returns:** $r_t = \frac{E_t - E_{t-1}}{E_{t-1}}$ for $E_{t-1} > 0$, starting from $E_0$ (`initial_capital`).
- **Sharpe Ratio:** Sample mean divided by sample standard deviation (`ddof=1`). Returns `None` when fewer than 2 finite returns exist or $s_r \le 10^{-15}$. Annualization is **never assumed** (`annualization_steps_per_year=None` by default; when supplied explicitly as $N$, it scales by $\sqrt{N}$):

$$
\text{Sharpe}_{\text{step}} = \frac{\bar{r}}{s_r}, \qquad \text{Sharpe}_{\text{ann}} = \text{Sharpe}_{\text{step}} \sqrt{N}
$$

- **Maximum Drawdown:**

$$
\text{Peak}_t = \max_{0 \le k \le t} E_k, \qquad \text{DD}_{\text{abs}} = \max_t (\text{Peak}_t - E_t), \qquad \text{DD}_{\text{pct}} = \max_{t: \text{Peak}_t > 0} \frac{\text{Peak}_t - E_t}{\text{Peak}_t}
$$

- **Fill Rate & Win Rate:**

$$
\text{FillRate} = \min\left(1,\; \frac{\sum Q_{\text{filled}}}{\sum Q_{\text{submitted}}}\right), \qquad \text{WinRate} = \frac{\sum_{t \in \text{Closing}} \mathbb{I}[(\Delta \text{PnL}_{\text{realized},t} - \text{fee}_t) > 0]}{\lvert \text{ClosingTrades} \rvert}
$$

### 5. Delayed Post-Trade Markout & Toxicity Score (`adverse_selection.py`)
Fills at step $t_f$ are queued and evaluated only once simulation step $t \ge t_f + h$ (default `markout_horizon_steps` $h = 4$), preventing look-ahead:

$$
\text{markout} = \text{sign}(\text{side}) \cdot (M_t - M_{t_f}), \quad \text{BUY} \mapsto +1,\; \text{SELL} \mapsto -1
$$

Over a rolling window (default `20`, `ewma_alpha = 0.30`, `markout_scale = 0.50`, `min_samples = 5`):

$$
\mathrm{LossNorm} = \min\left(1,\; \frac{\max(0, -\mathrm{EWMA})}{\mathrm{MarkoutScale}}\right), \qquad \mathrm{RawScore} = 0.5 \, f_{\text{adverse}} + 0.5 \, \mathrm{LossNorm} + 0.15 \, \mathbb{I}_{\text{sustained}}
$$

$$
\mathrm{ToxicityScore} = \min\left(1,\; \max\left(0,\; \mathrm{RawScore} \cdot \min\left(1,\; \frac{n}{n_{\min}}\right)\right)\right)
$$

Side-specific `buy_toxicity_score` and `sell_toxicity_score` are computed identically on per-side rolling buffers.

---

## H. Risk Management

`RiskDecisionEngine` (`src/marketmaker/risk/engine.py`) enforces layered controls before quotes reach the order book:

1. **Cumulative Loss Kill Switch (`LOSS_LIMIT`):** When net `total_pnl <= -max_loss_limit` (default `$1,000.00`), `RiskAction.KILL_SWITCH` triggers immediately, cancels all resting agent quotes (`cancel_existing_quotes=True`), sets `allow_bid=False, allow_ask=False`, and latches halted (`latch_kill_switch=True`) for the remainder of the run.
2. **Inventory & Exposure Ceilings (`INVENTORY_LIMIT`):** Pre-trade `allowed_order_size()` clamps submitted bid/ask quantities so filled exposure cannot exceed `max_abs_inventory` (`100` units) or `max_gross_exposure` (`$15,000.00`). If remaining headroom on a side is `0`, `PAUSE_BUY` or `PAUSE_SELL` disables that side.
3. **Warning-Band Scaling (`INVENTORY_WARNING`):** Reaching `70%` inventory utilization or `75%` exposure/loss warning triggers `WIDEN_SPREAD` (`warning_spread_multiplier = 1.50x`) and `REDUCE_QUOTE_SIZE` (`warning_size_multiplier = 0.50x`).
4. **Toxic Flow Escalation:**
   - Overall toxicity $\ge 0.45$: widens spread (`2.50x`) and cuts size (`0.50x`).
   - One-sided toxicity (`buy_tox >= 0.75` or `sell_tox >= 0.75`): pauses the toxic side (`PAUSE_BUY` / `PAUSE_SELL`).
   - Critical toxicity ($\ge 0.88$) or sustained two-sided toxicity ($\ge 0.75$): emits `CANCEL_QUOTES`, halting quoting until rolling markouts recover.
5. **Audit Persistence:** Every step's `primary_action`, `actions`, `limit_status`, multipliers, toxicity score, quoted prices, and textual `reasons` are persisted to the SQLite `risk_decisions` table.

---

## I. Benchmarking Methodology & Empirical Results

Implemented in `src/marketmaker/analytics/benchmark.py` and executed via `scripts/run_benchmark.py`:

- **Scenarios (5):**
  1. `NORMAL` — Symmetric baseline stochastic regime ($\mu = 0, \sigma = 0.15$).
  2. `TRENDING` — Directional drift ($\mu = 0.06, \sigma = 0.18$, buy probability `0.58`).
  3. `HIGH_VOLATILITY` — Elevated diffusion variance ($\sigma = 0.65$, order size mean `14`).
  4. `TOXIC_ORDER_FLOW` — Exogenous informed flow (`toxic_flow_probability = 0.70`) aligned with `3`-step forward exogenous price innovations (applied strictly to exogenous orders, never exposed to either agent).
  5. `STRESS_MARKET` — Phased regime combining an upward shock (`drift = +0.35, vol = 0.90, buy_prob = 0.72` over steps 20%–42%) and downward crash (`drift = -0.45, vol = 1.05, buy_prob = 0.25` over steps 55%–78%).
- **Fairness Protocol:** Both `adaptive` and `fixed_baseline` execute against identical pre-generated `MarketEvent` streams, `$10,000.00` starting capital, `1.0 bps` transaction fee (`zero_fee_assumptions=False`), `300` steps per run (`dt = 1.0s`).
- **Splits & Total Runs:** Development seeds `[11, 22, 33, 44, 55]` and Held-Out Out-of-Sample (OOS) seeds `[101, 202, 303, 404, 505]` $\implies$ **5 scenarios $\times$ 10 seeds $\times$ 2 strategies = 100 total runs**.
- **Statistical Test:** Two-sided 95% paired Student-$t$ interval across $n = 5$ seeds per split/scenario ($\text{df} = 4$, critical value $2.7764$):

$$
d_i = \text{PnL}_{\text{adaptive}, i} - \text{PnL}_{\text{baseline}, i}
$$

### Out-of-Sample (`evaluation_oos`) Aggregate Results (`300` steps, `1.0 bps` fee, `$10,000` capital)

<p align="center">
  <img src="docs/assets/oos_pnl_comparison.svg" alt="Out-of-Sample Mean P&L Comparison Across Scenarios" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/oos_equity_curves.svg" alt="Out-of-Sample Mean Equity Curves Across Adversarial Regimes" width="100%" />
</p>

| Scenario | Strategy | Mean P&L (USD) | 95% CI (USD) | Sharpe / Step | Worst DD (%) | Mean Fill Rate | Throughput (steps/s) |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| `NORMAL` | `adaptive` | +164.00 | [-233.93, +561.93] | 0.0716 | 4.05% | 74.5% | 4,271.7 |
| `NORMAL` | `fixed_baseline` | +334.47 | [+117.98, +550.96] | 0.1554 | 2.21% | 69.0% | 2,244.5 |
| `TRENDING` | `adaptive` | +1,626.72 | [+1,253.23, +2,000.21] | 0.3255 | 1.06% | 80.8% | 4,999.0 |
| `TRENDING` | `fixed_baseline` | -1,674.00 | [-2,905.71, -442.30] | -0.1830 | 28.85% | 82.2% | 1,847.5 |
| `HIGH_VOLATILITY` | `adaptive` | +511.41 | [+170.07, +852.75] | 0.0358 | 18.02% | 96.6% | 3,589.0 |
| `HIGH_VOLATILITY` | `fixed_baseline` | +441.30 | [-256.80, +1,139.39] | 0.0598 | 9.28% | 94.5% | 1,967.4 |
| `TOXIC_ORDER_FLOW` | `adaptive` | +301.29 | [-214.33, +816.90] | 0.0439 | 2.57% | 50.2% | 5,653.9 |
| `TOXIC_ORDER_FLOW` | `fixed_baseline` | -1,467.57 | [-2,309.34, -625.80] | -0.0645 | 29.00% | 58.4% | 2,804.5 |
| `STRESS_MARKET` | `adaptive` | +829.91 | [-1,797.72, +3,457.54] | 0.0259 | 36.56% | 94.4% | 3,089.7 |
| `STRESS_MARKET` | `fixed_baseline` | +2,084.77 | [-531.90, +4,701.44] | 0.1002 | 26.81% | 91.9% | 1,845.2 |

### Paired Comparison (`Adaptive - Fixed Baseline`, OOS `df = 4`)

| Scenario | Mean Diff (USD) | 95% Paired CI (USD) | Wins (Adapt / Base) | Significant (95%) |
| --- | ---: | --- | :---: | :---: |
| `NORMAL` | -170.47 | [-447.71, +106.76] | 1 / 4 | No |
| `TRENDING` | +3,300.72 | [+1,745.75, +4,855.69] | 5 / 0 | **Yes** |
| `HIGH_VOLATILITY` | +70.12 | [-790.70, +930.93] | 2 / 3 | No |
| `TOXIC_ORDER_FLOW` | +1,768.85 | [+545.46, +2,992.25] | 5 / 0 | **Yes** |
| `STRESS_MARKET` | -1,254.86 | [-3,363.43, +853.70] | 2 / 3 | No |

> **Sample Size Caveat:** With only $n = 5$ seeds per split (`df = 4`, critical value `2.7764`), confidence intervals are wide. The adaptive agent demonstrates strong, statistically significant protection in `TRENDING` (both dev and OOS) and `TOXIC_ORDER_FLOW` (OOS `5/5` wins, dev `4/5` wins), while symmetric `fixed_baseline` captures tighter spread volume in `NORMAL` and during balanced crash reversals in `STRESS_MARKET`. Universal superiority across all market regimes is not claimed.

---

## J. Performance and Testing

### Automated Test Suites (Verified Passing)
- **Backend Suite (`pytest`):** **73 passed in 26.91s** (`tests/unit/`, `tests/invariants/`, `tests/integration/`, `tests/api/`, `tests/stress/`).
  - Stress tests cover all 5 market scenarios, sudden upward/downward shocks, inventory & loss limit breaches, kill-switch latching, repeated submissions, partial fills, and inventory reversals.
- **Frontend Suite (`vitest run`):** **3 test files, 10 passed** (`api.test.js`, `SimulationContext.test.jsx`, `DashboardPages.test.jsx`) verifying `AbortController` cleanup, exponential-backoff reconnect, skeleton/empty states, `/api/system/metrics` rendering, `ErrorBoundary` recovery, `INVENTORY_LIMIT` styling, and collapsible sidebar toggles.

### Throughput, SQLite Persistence & Memory Benchmarks
1. **Pure In-Memory Simulation (Stage 5, no DB/profiling overhead):** **1,845–5,654 steps/s** across the 5 OOS scenarios (`benchmark_summary.json` / `scripts/run_benchmark.py`).
2. **End-to-End FastAPI + SQLite Persistence (`scripts/benchmark_stage8.py`, `TOXIC_ORDER_FLOW`, `seed=42`, `tracemalloc` active):**
   Compares unbatched single-step transactions (`batch_size=1`) vs. batched WAL persistence (`batch_size=50`, `checkpoint_interval=10`):

<p align="center">
  <img src="docs/assets/stage8_sqlite_speedup.svg" alt="Stage 8 SQLite Batching Speedup Benchmark" width="100%" />
</p>

| Steps | Before (`batch=1`) | Before Throughput | After (`batch=50`, WAL) | After Throughput | Speedup | Total DB Write (`after`) | API Read P95 (`after`) | `tracemalloc` Peak (`after`) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 2.7375 s | 36.53 steps/s | 0.6102 s | 163.88 steps/s | 4.49x | 109.55 ms | 426.73 ms | 3.95 MB |
| 1,000 | 23.1474 s | 43.20 steps/s | 3.2381 s | 308.82 steps/s | 7.15x | 745.35 ms | 480.75 ms | 23.45 MB |
| 5,000 | 79.9148 s | 62.57 steps/s | 20.1303 s | 248.38 steps/s | 3.97x | 5,291.66 ms | 1,471.96 ms | 77.89 MB |
| 10,000 | 147.8253 s | 67.65 steps/s | 30.0142 s | 333.18 steps/s | 4.93x | 4,017.63 ms | 1,481.84 ms | 121.44 MB |

> Note: `scripts/benchmark_stage8.py` executes with `tracemalloc.start()` active and full per-step SQLite row insertion across 5 tables; pure unprofiled Stage 5 in-memory simulation runs significantly faster (~1,845–5,654 steps/s).

---

## K. Frontend Documentation

The primary UI is a **React + Vite** institutional quantitative terminal (`frontend/`) with a deep navy glassmorphism theme, translucent blurred surfaces, cyan/violet accents, and semantic emerald/red P&L styling:

- **Fixed Collapsible Navigation Rail:** Desktop sidebar (`Sidebar.jsx`) stays pinned (`position: fixed`, `100dvh`) without scrolling off-screen and collapses cleanly between `264px` and a `76px` icon rail (persisted in `localStorage`).
- **Six Routed Terminal Views:**
  1. **Overview (`/`):** Simulation launcher (`strategy`, `scenario`, `seed`, `steps`, `risk_aversion`, `base_half_spread`, `max_abs_inventory`, live streaming toggle), 6 KPI cards, Net Equity curve, Mid vs. Reservation Price chart, Adaptive vs. Baseline quote snapshot table, and recent fills.
  2. **Order Book & Quotes (`/orderbook`):** Live Limit Order Book depth chart, quote snapshot comparison, filterable order lifecycle log, and executed trades table.
  3. **Risk & Toxicity (`/risk`):** Kill-switch alert banner, spread/size multipliers, overall & side-specific toxicity scores, EWMA markout, toxicity trajectory, risk action distribution, and decision reasons log.
  4. **Analytics & P&L (`/analytics`):** Realized/unrealized P&L, spread capture, drawdown %, signed inventory trajectory, quoted spread chart, **Observed System Telemetry & Persistence** (`/api/system/metrics`), and CSV downloads.
  5. **Benchmarks (`/benchmarks`):** OOS vs. Development selector, on-demand `POST /api/benchmarks/run` execution, P&L bar charts, and 95% Student-$t$ paired comparison tables.
  6. **Session History (`/sessions`):** SQLite persisted session browser with one-click archive inspection.
- **Resilience Features:** `ErrorBoundary` view recovery, shimmer loading skeletons (`Skeleton.jsx`), `AbortController` stale-request cancellation, duplicate-poll prevention, and exponential-backoff reconnection (`1s → 2s → 4s → 8s → 15s`).

*(No static screenshot image file is committed in the repository; run the dev server or Vite preview to view the live terminal.)*

---

## L. Installation and Execution

### 1. Prerequisites
- Python `3.11` (`>=3.11,<3.12`)
- Node.js `>=20.15` and `npm`
- Optional for containerized deployment: Docker Desktop / Docker Engine with Docker Compose v2

### 2. Python Environment & Dependencies
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Start the FastAPI Backend
*(If a root `.env` file copied from `.env.production.example` exists, remove it before local Windows runs so `config/default.yaml` resolves `data/marketmaker.db` and `http://127.0.0.1:5173` CORS.)*
```powershell
$env:PYTHONPATH = "src"
uvicorn marketmaker.api.routes:app --host 127.0.0.1 --port 8000
```

### 4. Frontend Installation & Startup (Second Terminal)
```powershell
Set-Location frontend
Copy-Item .env.example .env
npm install
npm run dev
```
Open `http://127.0.0.1:5173` in your browser.

### 5. Running Automated Tests
```powershell
# Backend tests (74 tests)
.\venv\Scripts\python.exe -m pytest -v

# Frontend tests & production bundle build (10 tests)
Set-Location frontend
npm test
npm run build
```

### 6. Running Benchmarks & Generating Plotly HTML Reports
```powershell
$env:PYTHONPATH = "src"
.\venv\Scripts\python.exe scripts/run_market_simulation.py
.\venv\Scripts\python.exe scripts/run_benchmark.py
.\venv\Scripts\python.exe scripts/generate_benchmark_report.py
.\venv\Scripts\python.exe scripts/benchmark_stage8.py
```

### 7. Docker Compose & Pre-Built GHCR Images
```powershell
Copy-Item .env.production.example .env
docker compose up -d --build
```
- **Frontend (Nginx + React SPA):** `http://localhost:8080`
- **Backend (FastAPI + Uvicorn, non-root `appuser`, 1 worker):** `http://localhost:8000`
- **Pre-Built Registry Images (published via GitHub Actions on `main`):**
  - Backend image: `ghcr.io/raksha1309/yubi-marketmaker-ai-backend:latest` ([GitHub Package](https://github.com/Raksha1309/Yubi-MarketMaker-AI/pkgs/container/yubi-marketmaker-ai-backend))
  - Frontend image: `ghcr.io/raksha1309/yubi-marketmaker-ai-frontend:latest` ([GitHub Package](https://github.com/Raksha1309/Yubi-MarketMaker-AI/pkgs/container/yubi-marketmaker-ai-frontend))
  - Pull commands:
    ```bash
    docker pull ghcr.io/raksha1309/yubi-marketmaker-ai-backend:latest
    docker pull ghcr.io/raksha1309/yubi-marketmaker-ai-frontend:latest
    ```
- *(Note: GHCR hosts downloadable container images rather than an always-on live browser runtime; to run locally behind SSL-inspecting proxies or antivirus HTTPS scanners, ensure the Docker VM trusts your root CA.)*

### 8. Single-URL Cloud Deployment (Live on Render)
- **Live Application:** [https://yubi-marketmaker-ai-178a.onrender.com](https://yubi-marketmaker-ai-178a.onrender.com)
- Both [Dockerfile](Dockerfile) and [Dockerfile.cloud](Dockerfile.cloud) build the Vite + React SPA into `/app/static` (`MM_STATIC_DIR=/app/static`) and serve both the UI and FastAPI endpoints (`/api/*`, `/health`, `/ready`) from a single Uvicorn process bound to `0.0.0.0:$PORT`, configured for one-click Render deployment via [render.yaml](render.yaml).

---

## M. One-Command Execution (MANDATORY)

To run the entire verification suite, execute the 100-run multi-scenario out-of-sample benchmark, and generate all Plotly HTML evaluation charts end-to-end in a single command (verified wall-clock runtime: **50.47 seconds**, well within the 3-minute requirement):

**Windows PowerShell (Verified):**
```powershell
$env:PYTHONPATH = "src"; .\venv\Scripts\python.exe -m pytest -q; if ($LASTEXITCODE -eq 0) { .\venv\Scripts\python.exe scripts/run_benchmark.py }; if ($LASTEXITCODE -eq 0) { .\venv\Scripts\python.exe scripts/generate_benchmark_report.py }
```

**Linux / macOS Shell:**
```bash
PYTHONPATH=src python -m pytest -q && PYTHONPATH=src python scripts/run_benchmark.py && PYTHONPATH=src python scripts/generate_benchmark_report.py
```

**Verified Execution Flow & Outputs:**
1. Runs all `74` backend tests covering unit behavior, invariants, API reliability, stress scenarios, and batched persistence.
2. Executes `scripts/run_benchmark.py` (`100` runs $\times$ `300` steps across 5 scenarios and 10 seeds at `1.0 bps` fee), writing `benchmark_summary.json`, `benchmark_metrics.csv`, `benchmark_equity.csv`, and `benchmark_trades.csv` to `data/benchmark_results/`.
3. Generates 5 interactive Plotly HTML reports (`equity_curves.html`, `drawdown_curves.html`, `inventory_trajectories.html`, `regime_comparison.html`, `spreads_and_markouts.html`) in `data/benchmark_results/charts/`.

---

## N. API Documentation

Interactive OpenAPI documentation is available at `GET /docs` and `GET /redoc` in development mode (disabled by default when `MM_SECURITY__ENVIRONMENT=production`).

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Database connectivity & liveness status (`200` / `503`) |
| `GET` | `/ready` | Readiness check for new simulation requests (`503` during shutdown) |
| `GET` | `/api/status` | Service metadata, sanitized `database_name`, persisted session count, simulation status |
| `GET` | `/api/config` | Dynamic strategies, scenarios, validation limits, simulation & benchmark defaults |
| `GET` | `/api/system/metrics` | API request/error counts, P50/P95 latency, RSS memory MB, DB batch metrics, sim throughput |
| `POST` | `/api/simulation/start` | Validate parameters and start synchronous or background simulation (`409` if already running) |
| `POST` | `/api/simulation/stop` | Request clean cancellation and atomic batch flush of active background run |
| `GET` | `/api/simulation/status` | Current simulation lifecycle state and progress percentage |
| `GET` | `/api/market/state` | Latest mid-price, regime, and Adaptive vs. Baseline quote snapshots |
| `GET` | `/api/orderbook` | Active in-memory Limit Order Book bid/ask depth levels |
| `GET` | `/api/orders` | Persisted order lifecycle records filtered optionally by `session_id` and `owner_id` |
| `GET` | `/api/trades` | Executed trade records with fill prices, spreads, fees, and realized P&L deltas |
| `GET` | `/api/inventory` | Current snapshot and full step-by-step inventory & equity history |
| `GET` | `/api/risk` | Current `RiskDecision`, `AdverseSelectionSnapshot`, and step risk history |
| `GET` | `/api/analytics` | Full `PerformanceMetrics` and step execution latency summary |
| `GET` | `/api/benchmarks` | Latest persisted SQLite or JSON benchmark summary and paired comparisons |
| `POST` | `/api/benchmarks/run` | Trigger on-demand multi-scenario benchmark suite and persist to SQLite |
| `GET` | `/api/sessions` | List recent SQLite-persisted simulation sessions |
| `GET` | `/api/sessions/{session_id}` | Retrieve full session details, metrics, snapshots, risk log, orders, trades, and events |

---

## O. Limitations and Future Improvements

- **Simplified Microstructure:** Discrete time steps with Brownian mid-prices and market-order arrivals omit sub-millisecond queue priority competition, limit-order cancellations by background participants, and multi-level book impact.
- **Single-Instrument Simulation:** Models one asset vs. USD cash rather than correlated multi-asset inventory hedging.
- **Single Concurrent Simulation Slot:** `SimulationService` runs one active in-memory simulation at a time (`HTTP 409` on concurrent starts) to guarantee deterministic CPU/SQLite isolation.
- **SQLite Write Throughput Ceiling:** Even with `batch_size=50` WAL transactions, SQLite serializes writes on a single lock, limiting horizontal scale relative to partitioned time-series stores or distributed task queues.
- **No Historical LOB Depth Reconstruction:** Archived sessions store orders, trades, and step snapshots, not full historical per-step depth ladders (`/api/orderbook` serves live active-session depth only).
- **No Live Exchange Connectivity:** Simulation-only by design.

---

## P. Disclaimer

This project is an academic and engineering simulation built for the **VIT X Yubi Engineering Campus Challenge (Problem Statement 3)**. It contains no live brokerage or exchange integrations, processes no real financial orders or capital, and its simulated benchmark results must not be interpreted as live trading performance guarantees.
