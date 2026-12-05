import Plot from "react-plotly.js";
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Gauge,
  Layers,
  Play,
  ShieldCheck,
  Square,
  TrendingUp,
} from "lucide-react";
import { useSimulation } from "../context/SimulationContext";
import { KpiSkeletonGrid, PanelSkeleton } from "../components/Skeleton";

function fmtMoney(val) {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (!Number.isFinite(num)) return "—";
  const sign = num > 0 ? "+" : num < 0 ? "-" : "";
  return `${sign}$${Math.abs(num).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function fmtNum(val, digits = 2) {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  return Number.isFinite(num) ? num.toFixed(digits) : "—";
}

export default function Overview() {
  const {
    backendConfig,
    simParams,
    setSimParams,
    resetParamsToDefaults,
    activeSessionId,
    isHistorical,
    apiOnline,
    loading,
    submitting,
    error,
    simulationStatus,
    marketState,
    trades,
    inventory,
    risk,
    analytics,
    startSimulation,
    stopSimulation,
    resetToLatest,
  } = useSimulation();

  const metrics = analytics?.metrics || null;
  const currInv = inventory?.current || null;
  const invHistory = inventory?.history || [];
  const riskHistory = risk?.history || [];
  const currRisk = risk?.current_decision || null;
  const adaptiveQ = marketState?.adaptive_quote || null;
  const baselineQ = marketState?.baseline_quote || null;

  const isRunning = simulationStatus?.status === "RUNNING";
  const hasData = Boolean(marketState?.has_data && invHistory.length > 0);

  const totalPnl = metrics?.total_pnl ?? currInv?.total_pnl ?? null;
  const totalPnlNum = totalPnl !== null ? Number(totalPnl) : 0;
  const pnlTone = totalPnl === null ? "cyan" : totalPnlNum >= 0 ? "positive" : "negative";

  const equityNum = metrics?.final_equity ?? currInv?.equity ?? null;
  const invQty = currInv?.inventory ?? null;
  const sharpeVal = metrics?.sharpe_ratio_per_step ?? null;
  const maxDdPct = metrics?.max_drawdown_pct ?? null;
  const fillRate = metrics?.fill_rate ?? null;
  const toxicity = currRisk?.toxicity_score ?? null;

  const stepsX = invHistory.map((row) => row.step);
  const equityY = invHistory.map((row) => Number(row.equity));
  const midY = invHistory.map((row) => Number(row.mark_price));
  const resPriceY = riskHistory.map((row) =>
    row.reservation_price !== null && row.reservation_price !== undefined
      ? Number(row.reservation_price)
      : null
  );

  const updateParam = (key, value) => {
    setSimParams((prev) => ({ ...prev, [key]: value }));
  };

  return (
    <>
      {error ? (
        <div className="status-banner status-banner--error" role="alert">
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <AlertTriangle size={18} className="text-negative" />
            <div>
              <strong>Backend Communication Issue:</strong>{" "}
              <span className="text-muted">{error}</span>
            </div>
          </div>
          {apiOnline === false ? (
            <span className="badge badge--negative">Backend Disconnected</span>
          ) : null}
        </div>
      ) : null}

      <div className={`status-banner ${isHistorical ? "status-banner--historical" : ""}`}>
        <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
          <span className={`badge ${isHistorical ? "badge--warn" : "badge--cyan"}`}>
            {isHistorical ? "HISTORICAL ARCHIVE" : "CURRENT / LIVE SESSION"}
          </span>
          <span className="mono" style={{ fontSize: "0.82rem" }}>
            Session: <strong>{activeSessionId || "None"}</strong>
          </span>
          {simulationStatus ? (
            <span className="text-muted" style={{ fontSize: "0.82rem" }}>
              Lifecycle: <strong className="mono">{simulationStatus.status}</strong> (
              {simulationStatus.steps_completed}/{simulationStatus.num_steps} steps)
            </span>
          ) : null}
        </div>
        {isHistorical ? (
          <button type="button" className="btn-ghost" onClick={resetToLatest}>
            Return to Latest Session
          </button>
        ) : null}
      </div>

      {/* Interactive Simulation Control Bar */}
      <section className="glass-card" aria-label="Simulation Controls">
        <div className="panel-header">
          <h2 className="panel-title">
            <Play size={16} className="text-cyan" />
            <span>Simulation Control Panel</span>
          </h2>
          <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn-ghost"
              onClick={resetParamsToDefaults}
              disabled={!backendConfig || isRunning}
              title="Reset controls to backend defaults"
            >
              Reset Defaults
            </button>
            <button
              type="button"
              className="btn-primary"
              onClick={startSimulation}
              disabled={submitting || isRunning || apiOnline === false || !simParams}
            >
              <Play size={14} />
              <span>{submitting ? "Starting..." : "Start Simulation"}</span>
            </button>
            <button
              type="button"
              className="btn-danger"
              onClick={stopSimulation}
              disabled={!isRunning || submitting}
            >
              <Square size={14} />
              <span>Stop</span>
            </button>
          </div>
        </div>

        {!simParams ? (
          <p className="text-muted" style={{ margin: 0 }}>
            Loading dynamic simulation parameters from FastAPI <code>/api/config</code>...
          </p>
        ) : (
          <div className="control-grid">
            <label className="form-field">
              <span className="form-label">Strategy</span>
              <select
                className="select-control"
                value={simParams.strategy_name}
                onChange={(e) => updateParam("strategy_name", e.target.value)}
              >
                {(backendConfig?.strategies || []).map((st) => (
                  <option key={st.id} value={st.id}>
                    {st.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="form-field">
              <span className="form-label">Scenario</span>
              <select
                className="select-control"
                value={simParams.scenario}
                onChange={(e) => updateParam("scenario", e.target.value)}
              >
                {(backendConfig?.scenarios || []).map((sc) => (
                  <option key={sc} value={sc}>
                    {sc}
                  </option>
                ))}
              </select>
            </label>

            <label className="form-field">
              <span className="form-label">Seed</span>
              <input
                type="number"
                min="0"
                className="input-control"
                value={simParams.seed}
                onChange={(e) => updateParam("seed", e.target.value)}
              />
            </label>

            <label className="form-field">
              <span className="form-label">Steps</span>
              <input
                type="number"
                min={backendConfig?.limits?.min_num_steps ?? 1}
                max={backendConfig?.limits?.max_num_steps ?? 10000}
                className="input-control"
                value={simParams.num_steps}
                onChange={(e) => updateParam("num_steps", e.target.value)}
              />
            </label>

            <label className="form-field">
              <span className="form-label">Fee (bps)</span>
              <input
                type="number"
                min="0"
                step="0.5"
                className="input-control"
                value={simParams.fee_rate_bps}
                onChange={(e) => updateParam("fee_rate_bps", e.target.value)}
              />
            </label>

            <label className="form-field">
              <span className="form-label">Base Half-Spread</span>
              <input
                type="number"
                min="0.01"
                step="0.01"
                className="input-control"
                value={simParams.base_half_spread}
                onChange={(e) => updateParam("base_half_spread", e.target.value)}
              />
            </label>

            <label className="form-field">
              <span className="form-label">Max Inventory</span>
              <input
                type="number"
                min="1"
                max={backendConfig?.limits?.max_abs_inventory ?? 100000}
                step="10"
                className="input-control"
                value={simParams.max_abs_inventory}
                onChange={(e) => updateParam("max_abs_inventory", e.target.value)}
              />
            </label>

            <label className="form-field">
              <span className="form-label">Max Loss ($)</span>
              <input
                type="number"
                min="10"
                step="50"
                className="input-control"
                value={simParams.max_loss_limit}
                onChange={(e) => updateParam("max_loss_limit", e.target.value)}
              />
            </label>

            <label className="form-field">
              <span className="form-label">Quote Size</span>
              <input
                type="number"
                min="1"
                max={backendConfig?.limits?.max_quote_size ?? 1000}
                className="input-control"
                value={simParams.quote_size}
                onChange={(e) => updateParam("quote_size", e.target.value)}
              />
            </label>

            <label className="checkbox-field">
              <input
                type="checkbox"
                checked={Boolean(simParams.run_in_background)}
                onChange={(e) => updateParam("run_in_background", e.target.checked)}
              />
              <span>Stream live steps</span>
            </label>
          </div>
        )}
      </section>

      {!hasData && loading ? (
        <>
          <KpiSkeletonGrid />
          <PanelSkeleton />
        </>
      ) : null}

      {!hasData && !loading ? (
        <div className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">No Simulation Data Recorded Yet</h2>
            <span className="badge badge--cyan">Awaiting Run</span>
          </div>
          <p className="text-muted" style={{ margin: 0 }}>
            Click <strong>Start Simulation</strong> above to execute a deterministic run on the
            FastAPI backend and stream real observed metrics here.
          </p>
        </div>
      ) : null}

      {/* KPI Row */}
      {hasData ? (
        <>
          {metrics?.zero_fee_assumptions ? (
            <div className="status-banner status-banner--historical">
              <span>
                <strong>Zero-Fee Assumption Active:</strong> <code>fee_rate_bps = 0</code>.
                Do not infer real-world profitability from zero-fee results.
              </span>
            </div>
          ) : null}

          <section className="kpi-grid" aria-label="Performance KPIs">
            <article className="glass-card glass-card--interactive">
              <div className="kpi-card-header">
                <span>Total P&amp;L</span>
                <TrendingUp size={15} className={`text-${pnlTone}`} />
              </div>
              <div
                className={`kpi-value mono ${
                  pnlTone === "positive"
                    ? "text-positive"
                    : pnlTone === "negative"
                    ? "text-negative"
                    : "text-cyan"
                }`}
              >
                {fmtMoney(totalPnl)}
              </div>
              <div className="kpi-meta">
                <span>Fees: ${fmtNum(metrics?.total_transaction_costs ?? currInv?.cumulative_fees)}</span>
                <span className={`badge ${pnlTone === "negative" ? "badge--negative" : "badge--positive"}`}>
                  NET
                </span>
              </div>
            </article>

            <article className="glass-card glass-card--interactive">
              <div className="kpi-card-header">
                <span>Net Equity</span>
                <Layers size={15} className="text-cyan" />
              </div>
              <div className="kpi-value mono text-cyan">
                ${equityNum !== null ? Number(equityNum).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—"}
              </div>
              <div className="kpi-meta">
                <span>
                  Init: $
                  {fmtNum(metrics?.initial_capital ?? simParams?.initial_capital ?? null)}
                </span>
                <span className="badge badge--cyan">USD</span>
              </div>
            </article>

            <article className="glass-card glass-card--interactive">
              <div className="kpi-card-header">
                <span>Signed Inventory</span>
                <Activity size={15} className="text-violet" />
              </div>
              <div className="kpi-value mono text-violet">
                {invQty !== null ? `${invQty > 0 ? "+" : ""}${invQty} units` : "—"}
              </div>
              <div className="kpi-meta">
                <span>Avg |Inv|: {fmtNum(metrics?.average_abs_inventory, 1)}</span>
                <span className="badge badge--violet">POS</span>
              </div>
            </article>

            <article className="glass-card glass-card--interactive">
              <div className="kpi-card-header">
                <span>Max Drawdown</span>
                <ArrowDownRight size={15} className="text-negative" />
              </div>
              <div className="kpi-value mono text-negative">
                {maxDdPct !== null ? `-${(Number(maxDdPct) * 100).toFixed(2)}%` : "—"}
              </div>
              <div className="kpi-meta">
                <span>Sharpe/Step: {fmtNum(sharpeVal, 4)}</span>
                <span className="badge badge--negative">RISK</span>
              </div>
            </article>

            <article className="glass-card glass-card--interactive">
              <div className="kpi-card-header">
                <span>Fill Rate</span>
                <Gauge size={15} className="text-cyan" />
              </div>
              <div className="kpi-value mono text-cyan">
                {fillRate !== null ? `${(Number(fillRate) * 100).toFixed(1)}%` : "—"}
              </div>
              <div className="kpi-meta">
                <span>Execution Only (Not P&amp;L)</span>
                <span className="badge badge--cyan">{metrics?.trade_count ?? trades.length} fills</span>
              </div>
            </article>

            <article className="glass-card glass-card--interactive">
              <div className="kpi-card-header">
                <span>Toxicity &amp; Guardrail</span>
                <ShieldCheck
                  size={15}
                  className={
                    currRisk?.kill_switch_active || currRisk?.limit_status === "INVENTORY_LIMIT"
                      ? "text-negative"
                      : currRisk?.limit_status === "INVENTORY_WARNING"
                      ? "text-cyan"
                      : "text-positive"
                  }
                />
              </div>
              <div
                className={`kpi-value mono ${
                  currRisk?.kill_switch_active || currRisk?.limit_status === "INVENTORY_LIMIT"
                    ? "text-negative"
                    : "text-positive"
                }`}
              >
                {fmtNum(toxicity, 3)}
              </div>
              <div className="kpi-meta">
                <span title={currRisk?.primary_action || "—"}>
                  {currRisk?.primary_action || "—"}
                </span>
                <span
                  className={`badge ${
                    currRisk?.kill_switch_active ||
                    currRisk?.limit_status === "INVENTORY_LIMIT" ||
                    currRisk?.limit_status === "LOSS_LIMIT"
                      ? "badge--negative"
                      : currRisk?.limit_status === "INVENTORY_WARNING"
                      ? "badge--warn"
                      : currRisk?.limit_status
                      ? "badge--positive"
                      : "badge--cyan"
                  }`}
                >
                  {currRisk?.kill_switch_active ? "KILLED" : currRisk?.limit_status || "—"}
                </span>
              </div>
            </article>
          </section>

          {/* Primary Charts & Quote Comparison */}
          <section className="dashboard-grid-primary">
            <article className="glass-card">
              <div className="panel-header">
                <h2 className="panel-title">
                  <TrendingUp size={17} className="text-cyan" />
                  <span>Observed Net Equity Curve</span>
                </h2>
                <span className="badge badge--cyan mono">{invHistory.length} steps</span>
              </div>
              <Plot
                data={[
                  {
                    x: stepsX,
                    y: equityY,
                    type: "scatter",
                    mode: "lines",
                    name: "Net Equity ($)",
                    line: { color: "#22d3ee", width: 2.2 },
                  },
                ]}
                layout={{
                  autosize: true,
                  height: 300,
                  paper_bgcolor: "rgba(0,0,0,0)",
                  plot_bgcolor: "rgba(11, 18, 34, 0.55)",
                  font: { color: "#94a3b8", family: "Inter, sans-serif", size: 12 },
                  margin: { l: 60, r: 20, t: 20, b: 40 },
                  xaxis: { title: "Step", gridcolor: "rgba(148, 163, 184, 0.1)" },
                  yaxis: { title: "Equity ($)", gridcolor: "rgba(148, 163, 184, 0.1)" },
                }}
                config={{ responsive: true, displayModeBar: false }}
                style={{ width: "100%" }}
              />
            </article>

            <article className="glass-card">
              <div className="panel-header">
                <h2 className="panel-title">
                  <ArrowUpRight size={17} className="text-violet" />
                  <span>Adaptive vs. Baseline Quotes</span>
                </h2>
                <span className="badge badge--violet">Live API Snapshot</span>
              </div>
              {adaptiveQ && baselineQ ? (
                <div className="terminal-table-wrap">
                  <table className="terminal-table">
                    <thead>
                      <tr>
                        <th>Strategy</th>
                        <th>Mid</th>
                        <th>Reserv.</th>
                        <th>Bid</th>
                        <th>Ask</th>
                        <th>Half-Sprd</th>
                      </tr>
                    </thead>
                    <tbody className="mono">
                      <tr>
                        <td style={{ fontFamily: "var(--font-sans)" }}>Adaptive</td>
                        <td>{adaptiveQ.mid_price}</td>
                        <td className="text-violet">{adaptiveQ.reservation_price}</td>
                        <td className="text-positive">{adaptiveQ.bid.price}</td>
                        <td className="text-negative">{adaptiveQ.ask.price}</td>
                        <td className="text-cyan">{adaptiveQ.half_spread}</td>
                      </tr>
                      <tr>
                        <td style={{ fontFamily: "var(--font-sans)" }}>Fixed Baseline</td>
                        <td>{baselineQ.mid_price}</td>
                        <td>{baselineQ.reservation_price}</td>
                        <td className="text-positive">{baselineQ.bid.price}</td>
                        <td className="text-negative">{baselineQ.ask.price}</td>
                        <td className="text-cyan">{baselineQ.half_spread}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-muted" style={{ fontSize: "0.85rem" }}>
                  Showing latest persisted quote telemetry from SQLite archive below.
                </p>
              )}

              <div style={{ marginTop: "14px" }}>
                <Plot
                  data={[
                    {
                      x: stepsX,
                      y: midY,
                      type: "scatter",
                      mode: "lines",
                      name: "Mid Price",
                      line: { color: "#94a3b8", width: 1.8 },
                    },
                    {
                      x: riskHistory.map((r) => r.step),
                      y: resPriceY,
                      type: "scatter",
                      mode: "lines",
                      name: "Reservation Price",
                      line: { color: "#a78bfa", width: 1.8, dash: "dot" },
                    },
                  ]}
                  layout={{
                    autosize: true,
                    height: 175,
                    paper_bgcolor: "rgba(0,0,0,0)",
                    plot_bgcolor: "rgba(11, 18, 34, 0.55)",
                    font: { color: "#94a3b8", size: 11 },
                    margin: { l: 48, r: 12, t: 10, b: 30 },
                    legend: { orientation: "h", y: 1.15 },
                    xaxis: { gridcolor: "rgba(148, 163, 184, 0.08)" },
                    yaxis: { gridcolor: "rgba(148, 163, 184, 0.08)" },
                  }}
                  config={{ responsive: true, displayModeBar: false }}
                  style={{ width: "100%" }}
                />
              </div>
            </article>
          </section>

          {/* Recent Executions */}
          <section className="glass-card">
            <div className="panel-header">
              <h2 className="panel-title">
                <Layers size={17} className="text-cyan" />
                <span>Recent Executed Fills</span>
              </h2>
              <span className="badge badge--cyan mono">{trades.length} total trades</span>
            </div>
            {trades.length === 0 ? (
              <p className="text-muted" style={{ margin: 0 }}>
                No trades executed in this session.
              </p>
            ) : (
              <div className="terminal-table-wrap">
                <table className="terminal-table">
                  <thead>
                    <tr>
                      <th>Trade ID</th>
                      <th>Step</th>
                      <th>Side</th>
                      <th>Qty</th>
                      <th>Exec Price</th>
                      <th>Mid @ Fill</th>
                      <th>Exec Spread</th>
                      <th>Fee</th>
                      <th>Realized Δ</th>
                    </tr>
                  </thead>
                  <tbody className="mono">
                    {trades.slice(-12).reverse().map((t) => {
                      const pnlDelta = Number(t.realized_pnl_delta);
                      return (
                        <tr key={t.trade_id}>
                          <td>{t.trade_id}</td>
                          <td>{t.step}</td>
                          <td>
                            <span
                              className={`badge ${
                                t.side === "BUY" ? "badge--positive" : "badge--negative"
                              }`}
                            >
                              {t.side}
                            </span>
                          </td>
                          <td>{t.execution_quantity}</td>
                          <td>{t.execution_price}</td>
                          <td>{t.mid_price_at_fill}</td>
                          <td>{t.execution_spread}</td>
                          <td>{t.fee_paid}</td>
                          <td
                            className={
                              pnlDelta > 0
                                ? "text-positive"
                                : pnlDelta < 0
                                ? "text-negative"
                                : "text-muted"
                            }
                          >
                            {fmtMoney(t.realized_pnl_delta)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      ) : null}
    </>
  );
}
