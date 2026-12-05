import Plot from "react-plotly.js";
import { Activity, Cpu, Download } from "lucide-react";
import { useSimulation } from "../context/SimulationContext";
import { PanelSkeleton } from "../components/Skeleton";

function downloadCsv(rows, filename) {
  if (!rows || rows.length === 0) return;
  const headers = Object.keys(rows[0]);
  const csvLines = [
    headers.join(","),
    ...rows.map((row) =>
      headers
        .map((h) => {
          const val = row[h] === null || row[h] === undefined ? "" : String(row[h]);
          return `"${val.replace(/"/g, '""')}"`;
        })
        .join(",")
    ),
  ];
  const blob = new Blob([csvLines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export default function AnalyticsPage() {
  const { activeSessionId, inventory, risk, analytics, trades, systemMetrics, loading } =
    useSimulation();
  const invHistory = inventory?.history || [];
  const riskHistory = risk?.history || [];
  const metrics = analytics?.metrics || null;
  const latency = analytics?.latency || null;

  const renderSystemTelemetry = () => {
    if (!systemMetrics) return null;
    const api = systemMetrics.api || {};
    const apiLat = api.api_latency_ms || {};
    const db = systemMetrics.database || {};
    const sim = systemMetrics.simulation || {};
    return (
      <section className="glass-card" aria-label="Backend System Telemetry">
        <div className="panel-header">
          <h2 className="panel-title">
            <Cpu size={17} className="text-violet" />
            <span>Observed System Telemetry &amp; Persistence</span>
          </h2>
          <span className="badge badge--violet mono">
            {systemMetrics.environment || "runtime"} · DB Batch {db.batch_size ?? "—"}
          </span>
        </div>
        <div className="telemetry-grid mono">
          <div className="telemetry-stat">
            <div className="form-label">API Requests / Errors</div>
            <div className="telemetry-stat-value">
              {api.api_request_count ?? "—"} /{" "}
              <span className={(api.http_error_count ?? 0) > 0 ? "text-negative" : "text-positive"}>
                {api.http_error_count ?? "—"}
              </span>
            </div>
          </div>
          <div className="telemetry-stat">
            <div className="form-label">API Latency P50 / P95</div>
            <div className="telemetry-stat-value text-cyan">
              {apiLat.p50 != null && apiLat.p95 != null
                ? `${Number(apiLat.p50).toFixed(2)}ms / ${Number(apiLat.p95).toFixed(2)}ms`
                : "—"}
            </div>
          </div>
          <div className="telemetry-stat">
            <div className="form-label">Batch Flushes / Avg Write</div>
            <div className="telemetry-stat-value">
              {db.batch_flush_count ?? "—"} /{" "}
              {db.avg_batch_write_ms != null ? `${Number(db.avg_batch_write_ms).toFixed(2)}ms` : "—"}
            </div>
          </div>
          <div className="telemetry-stat">
            <div className="form-label">DB TX Failures</div>
            <div
              className={`telemetry-stat-value ${
                (db.transaction_failure_count ?? 0) > 0 ? "text-negative" : "text-positive"
              }`}
            >
              {db.transaction_failure_count ?? "—"}
            </div>
          </div>
          <div className="telemetry-stat">
            <div className="form-label">Last Sim Throughput</div>
            <div className="telemetry-stat-value">
              {sim.last_simulation_steps_per_second != null
                ? `${Number(sim.last_simulation_steps_per_second).toFixed(1)} steps/s`
                : "—"}
            </div>
          </div>
          <div className="telemetry-stat">
            <div className="form-label">Process Memory</div>
            <div className="telemetry-stat-value">
              {api.process_memory_mb != null ? `${Number(api.process_memory_mb).toFixed(1)} MB` : "—"}
            </div>
          </div>
        </div>
      </section>
    );
  };

  if (loading && invHistory.length === 0) {
    return (
      <>
        {renderSystemTelemetry()}
        <PanelSkeleton />
      </>
    );
  }

  if (invHistory.length === 0) {
    return (
      <>
        {renderSystemTelemetry()}
        <div className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Performance Analytics &amp; P&amp;L</h2>
            <span className="badge badge--cyan">Awaiting Data</span>
          </div>
          <p className="text-muted" style={{ margin: 0 }}>
            Start or select a simulation session to view equity curves, drawdowns, spreads, and exports.
          </p>
        </div>
      </>
    );
  }

  let runningPeak = Number(metrics?.initial_capital ?? invHistory[0].equity);
  const drawdownSeries = invHistory.map((row) => {
    const eq = Number(row.equity);
    if (eq > runningPeak) runningPeak = eq;
    return runningPeak > 0 ? ((runningPeak - eq) / runningPeak) * 100.0 : 0.0;
  });

  const stepsX = invHistory.map((r) => r.step);

  return (
    <>
      {renderSystemTelemetry()}
      <section className="glass-card">
        <div className="panel-header">
          <h2 className="panel-title">
            <Activity size={17} className="text-cyan" />
            <span>Session Quantitative Summary ({activeSessionId})</span>
          </h2>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn-ghost"
              onClick={() => downloadCsv(invHistory, `${activeSessionId || "session"}_steps.csv`)}
            >
              <Download size={14} />
              <span>Export Steps CSV</span>
            </button>
            <button
              type="button"
              className="btn-ghost"
              disabled={trades.length === 0}
              onClick={() => downloadCsv(trades, `${activeSessionId || "session"}_trades.csv`)}
            >
              <Download size={14} />
              <span>Export Trades CSV</span>
            </button>
          </div>
        </div>

        {metrics ? (
          <div className="telemetry-grid mono">
            <div className="telemetry-stat">
              <div className="form-label">Realized P&amp;L</div>
              <div
                className={`telemetry-stat-value ${
                  Number(metrics.realized_pnl) >= 0 ? "text-positive" : "text-negative"
                }`}
              >
                {Number(metrics.realized_pnl) >= 0 ? "+" : "-"}$
                {Math.abs(Number(metrics.realized_pnl)).toFixed(2)}
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Unrealized P&amp;L</div>
              <div
                className={`telemetry-stat-value ${
                  Number(metrics.unrealized_pnl) >= 0 ? "text-positive" : "text-negative"
                }`}
              >
                {Number(metrics.unrealized_pnl) >= 0 ? "+" : "-"}$
                {Math.abs(Number(metrics.unrealized_pnl)).toFixed(2)}
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Win Rate (Closing)</div>
              <div className="telemetry-stat-value text-cyan">
                {(Number(metrics.win_rate) * 100).toFixed(1)}%
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Avg Quoted Spread</div>
              <div className="telemetry-stat-value">
                ${Number(metrics.average_quoted_spread).toFixed(4)}
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Avg Exec Spread</div>
              <div className="telemetry-stat-value">
                ${Number(metrics.average_execution_spread).toFixed(4)}
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Mean Markout</div>
              <div
                className={`telemetry-stat-value ${
                  Number(metrics.mean_markout) >= 0 ? "text-positive" : "text-negative"
                }`}
              >
                {Number(metrics.mean_markout).toFixed(4)}
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Adverse Markout Rate</div>
              <div className="telemetry-stat-value text-violet">
                {(Number(metrics.adverse_markout_rate) * 100).toFixed(1)}%
              </div>
            </div>
            <div className="telemetry-stat">
              <div className="form-label">Throughput</div>
              <div className="telemetry-stat-value">
                {latency ? `${Number(latency.steps_per_second).toFixed(1)} steps/s` : "—"}
              </div>
            </div>
          </div>
        ) : null}
      </section>

      <section className="dashboard-grid-secondary">
        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Net Equity &amp; Realized P&amp;L</h2>
          </div>
          <Plot
            data={[
              {
                x: stepsX,
                y: invHistory.map((r) => Number(r.equity)),
                type: "scatter",
                mode: "lines",
                name: "Net Equity",
                line: { color: "#10b981", width: 2.2 },
              },
            ]}
            layout={{
              autosize: true,
              height: 280,
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 60, r: 20, t: 15, b: 40 },
              xaxis: { title: "Step", gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Equity ($)", gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        </article>

        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Drawdown (%)</h2>
          </div>
          <Plot
            data={[
              {
                x: stepsX,
                y: drawdownSeries,
                type: "scatter",
                fill: "tozeroy",
                name: "Drawdown %",
                line: { color: "#ef4444", width: 2 },
              },
            ]}
            layout={{
              autosize: true,
              height: 280,
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 55, r: 20, t: 15, b: 40 },
              xaxis: { title: "Step", gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Drawdown (%)", gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        </article>

        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Signed Inventory Trajectory</h2>
          </div>
          <Plot
            data={[
              {
                x: stepsX,
                y: invHistory.map((r) => r.inventory),
                type: "scatter",
                mode: "lines",
                name: "Inventory",
                line: { color: "#22d3ee", width: 2 },
              },
            ]}
            layout={{
              autosize: true,
              height: 280,
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 55, r: 20, t: 15, b: 40 },
              xaxis: { title: "Step", gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Units", gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        </article>

        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Quoted Spread ($)</h2>
          </div>
          <Plot
            data={[
              {
                x: riskHistory.map((r) => r.step),
                y: riskHistory.map((r) =>
                  r.quoted_spread !== null && r.quoted_spread !== undefined
                    ? Number(r.quoted_spread)
                    : null
                ),
                type: "scatter",
                mode: "lines",
                name: "Quoted Spread",
                line: { color: "#a78bfa", width: 2 },
              },
            ]}
            layout={{
              autosize: true,
              height: 280,
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 55, r: 20, t: 15, b: 40 },
              xaxis: { title: "Step", gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Spread ($)", gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        </article>
      </section>
    </>
  );
}

