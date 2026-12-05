import Plot from "react-plotly.js";
import { AlertTriangle, ShieldAlert, ShieldCheck } from "lucide-react";
import { useSimulation } from "../context/SimulationContext";
import { PanelSkeleton } from "../components/Skeleton";

function riskActionBadgeClass(action) {
  if (action === "KILL_SWITCH" || action === "CANCEL_QUOTES") return "badge--negative";
  if (
    action === "PAUSE_BUY" ||
    action === "PAUSE_SELL" ||
    action === "WIDEN_SPREAD" ||
    action === "REDUCE_QUOTE_SIZE"
  ) {
    return "badge--warn";
  }
  return action === "NORMAL" ? "badge--positive" : "badge--cyan";
}

export default function RiskPage() {
  const { risk, loading } = useSimulation();
  const curr = risk?.current_decision || null;
  const asSnap = risk?.adverse_selection || null;
  const history = risk?.history || [];

  if (loading && !risk?.has_data && history.length === 0) {
    return <PanelSkeleton />;
  }

  if (!risk?.has_data && history.length === 0) {
    return (
      <div className="glass-card">
        <div className="panel-header">
          <h2 className="panel-title">Risk Monitor &amp; Adverse Selection</h2>
          <span className="badge badge--cyan">Awaiting Simulation</span>
        </div>
        <p className="text-muted" style={{ margin: 0 }}>
          No risk decisions recorded yet. Start a simulation from the Overview page.
        </p>
      </div>
    );
  }

  const actionCounts = history.reduce((acc, row) => {
    const k = row.primary_action || "UNKNOWN";
    acc[k] = (acc[k] || 0) + 1;
    return acc;
  }, {});

  return (
    <>
      {curr?.kill_switch_active ? (
        <div className="status-banner status-banner--error" role="alert">
          <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
            <AlertTriangle size={18} className="text-negative" />
            <strong>KILL SWITCH ACTIVATED — All quoting halted and resting quotes cancelled.</strong>
          </div>
          <span className="badge badge--negative">LOSS_LIMIT</span>
        </div>
      ) : null}

      <section className="kpi-grid">
        <article className="glass-card">
          <div className="kpi-card-header">
            <span>Primary Risk Action</span>
            <ShieldAlert
              size={15}
              className={
                curr?.primary_action === "KILL_SWITCH" || curr?.primary_action === "CANCEL_QUOTES"
                  ? "text-negative"
                  : curr?.primary_action === "NORMAL"
                  ? "text-positive"
                  : "text-cyan"
              }
            />
          </div>
          <div
            className={`kpi-value mono ${
              curr?.primary_action === "KILL_SWITCH" || curr?.primary_action === "CANCEL_QUOTES"
                ? "text-negative"
                : curr?.primary_action === "NORMAL"
                ? "text-positive"
                : "text-cyan"
            }`}
          >
            {curr?.primary_action || "—"}
          </div>
          <div className="kpi-meta">
            <span>Status</span>
            <span
              className={`badge ${
                curr?.limit_status === "LOSS_LIMIT" || curr?.limit_status === "INVENTORY_LIMIT"
                  ? "badge--negative"
                  : curr?.limit_status === "INVENTORY_WARNING"
                  ? "badge--warn"
                  : curr?.limit_status
                  ? "badge--positive"
                  : "badge--cyan"
              }`}
            >
              {curr?.limit_status || "—"}
            </span>
          </div>
        </article>

        <article className="glass-card">
          <div className="kpi-card-header">
            <span>Kill Switch</span>
            <ShieldCheck
              size={15}
              className={curr?.kill_switch_active ? "text-negative" : "text-positive"}
            />
          </div>
          <div
            className={`kpi-value mono ${
              curr?.kill_switch_active ? "text-negative" : "text-positive"
            }`}
          >
            {curr?.kill_switch_active ? "HALTED" : "ARMED / OK"}
          </div>
          <div className="kpi-meta">
            <span>
              Bid: {curr?.allow_bid ? "ON" : "PAUSED"} | Ask: {curr?.allow_ask ? "ON" : "PAUSED"}
            </span>
          </div>
        </article>

        <article className="glass-card">
          <div className="kpi-card-header">
            <span>Spread &amp; Size Mult</span>
          </div>
          <div className="kpi-value mono text-violet">
            {curr?.spread_multiplier != null && curr?.size_multiplier != null
              ? `${curr.spread_multiplier}x / ${curr.size_multiplier}x`
              : "—"}
          </div>
          <div className="kpi-meta">
            <span>Dynamic Risk Scaling</span>
          </div>
        </article>

        <article className="glass-card">
          <div className="kpi-card-header">
            <span>Overall Toxicity Score</span>
          </div>
          <div className="kpi-value mono text-cyan">
            {asSnap?.toxicity_score != null || curr?.toxicity_score != null
              ? Number(asSnap?.toxicity_score ?? curr?.toxicity_score).toFixed(3)
              : "—"}
          </div>
          <div className="kpi-meta">
            <span>Sustained: {asSnap?.sustained_toxicity ? "YES" : "NO"}</span>
          </div>
        </article>

        <article className="glass-card">
          <div className="kpi-card-header">
            <span>BUY / SELL Toxicity</span>
          </div>
          <div className="kpi-value mono text-violet">
            {asSnap?.buy_toxicity_score != null && asSnap?.sell_toxicity_score != null
              ? `${Number(asSnap.buy_toxicity_score).toFixed(2)} / ${Number(asSnap.sell_toxicity_score).toFixed(2)}`
              : "—"}
          </div>
          <div className="kpi-meta">
            <span>Side-Specific Markouts</span>
          </div>
        </article>

        <article className="glass-card">
          <div className="kpi-card-header">
            <span>EWMA Markout</span>
          </div>
          <div
            className={`kpi-value mono ${
              Number(asSnap?.ewma_markout ?? 0) >= 0 ? "text-positive" : "text-negative"
            }`}
          >
            {asSnap?.ewma_markout != null ? Number(asSnap.ewma_markout).toFixed(4) : "—"}
          </div>
          <div className="kpi-meta">
            <span>Finalized: {asSnap?.evaluated_count ?? "—"}</span>
          </div>
        </article>
      </section>

      <section className="dashboard-grid-secondary">
        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Adverse Selection Toxicity Over Time</h2>
          </div>
          <Plot
            data={[
              {
                x: history.map((r) => r.step),
                y: history.map((r) => Number(r.toxicity_score)),
                type: "scatter",
                mode: "lines",
                name: "Toxicity [0–1]",
                line: { color: "#a78bfa", width: 2 },
              },
            ]}
            layout={{
              autosize: true,
              height: 290,
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 50, r: 20, t: 20, b: 40 },
              xaxis: { title: "Step", gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Score", range: [0, 1], gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        </article>

        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Risk Action Distribution</h2>
          </div>
          <Plot
            data={[
              {
                x: Object.keys(actionCounts),
                y: Object.values(actionCounts),
                type: "bar",
                marker: { color: "#22d3ee" },
              },
            ]}
            layout={{
              autosize: true,
              height: 290,
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 50, r: 20, t: 20, b: 50 },
              xaxis: { gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Steps", gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        </article>
      </section>

      <section className="glass-card">
        <div className="panel-header">
          <h2 className="panel-title">Recent Risk Decisions</h2>
        </div>
        <div className="terminal-table-wrap">
          <table className="terminal-table">
            <thead>
              <tr>
                <th>Step</th>
                <th>Action</th>
                <th>Limit Status</th>
                <th>Toxicity</th>
                <th>Bid / Ask</th>
                <th>Reasons</th>
              </tr>
            </thead>
            <tbody className="mono">
              {history.slice(-25).reverse().map((r) => (
                <tr key={r.step}>
                  <td>{r.step}</td>
                  <td>
                    <span className={`badge ${riskActionBadgeClass(r.primary_action)}`}>
                      {r.primary_action}
                    </span>
                  </td>
                  <td>{r.limit_status}</td>
                  <td>{Number(r.toxicity_score).toFixed(3)}</td>
                  <td>
                    {r.quoted_bid ?? "—"} / {r.quoted_ask ?? "—"}
                  </td>
                  <td style={{ fontFamily: "var(--font-sans)", whiteSpace: "normal" }}>
                    {(r.reasons || []).join("; ") || "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

