import { useState } from "react";
import Plot from "react-plotly.js";
import { BarChart3, Play } from "lucide-react";
import { useSimulation } from "../context/SimulationContext";
import { PanelSkeleton } from "../components/Skeleton";

export default function BenchmarksPage() {
  const {
    backendConfig,
    benchParams,
    setBenchParams,
    benchmarks,
    benchmarkRunning,
    runBenchmarks,
    apiOnline,
    loading,
  } = useSimulation();
  const [split, setSplit] = useState("evaluation_oos");

  if (loading && !benchmarks) {
    return <PanelSkeleton />;
  }

  const available = Boolean(benchmarks?.available);
  const availableSplits = Array.from(
    new Set((benchmarks?.aggregates || []).map((a) => a.split).filter(Boolean))
  );
  const activeSplit =
    availableSplits.length > 0 && !availableSplits.includes(split)
      ? availableSplits[0]
      : split;
  const aggregates = (benchmarks?.aggregates || []).filter((a) => a.split === activeSplit);
  const paired = (benchmarks?.paired_comparisons || []).filter((p) => p.split === activeSplit);
  const strategyLabels = Object.fromEntries(
    (backendConfig?.strategies || []).map((s) => [s.id, s.label])
  );

  const adaptiveAggs = aggregates.filter((a) => a.strategy_name === "adaptive");
  const baselineAggs = aggregates.filter((a) => a.strategy_name === "fixed_baseline");

  const updateBenchParam = (key, value) => {
    setBenchParams((prev) => ({ ...(prev || {}), [key]: value }));
  };

  return (
    <>
      <section className="glass-card">
        <div className="panel-header">
          <h2 className="panel-title">
            <BarChart3 size={17} className="text-cyan" />
            <span>Controlled Multi-Scenario Benchmarks</span>
          </h2>
          <div style={{ display: "flex", gap: "10px", alignItems: "center", flexWrap: "wrap" }}>
            <select
              className="select-control"
              value={activeSplit}
              onChange={(e) => setSplit(e.target.value)}
            >
              {(availableSplits.length > 0
                ? availableSplits
                : ["evaluation_oos", "development"]
              ).map((sp) => (
                <option key={sp} value={sp}>
                  {sp === "evaluation_oos"
                    ? "Out-of-Sample Evaluation Split"
                    : sp === "development"
                    ? "Development Split"
                    : sp}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn-primary"
              disabled={benchmarkRunning || apiOnline === false || !benchParams}
              onClick={() => runBenchmarks()}
            >
              <Play size={14} />
              <span>{benchmarkRunning ? "Running Suite..." : "Run Fresh Benchmark"}</span>
            </button>
          </div>
        </div>

        {benchParams ? (
          <div className="control-grid" style={{ marginBottom: "16px" }}>
            <label className="form-field">
              <span className="form-label">Steps / Run</span>
              <input
                type="number"
                min={backendConfig?.limits?.min_bench_steps ?? 2}
                max={backendConfig?.limits?.max_bench_steps ?? 2000}
                className="input-control"
                value={benchParams.num_steps}
                onChange={(e) => updateBenchParam("num_steps", e.target.value)}
              />
            </label>
            <label className="form-field">
              <span className="form-label">Fee (bps)</span>
              <input
                type="number"
                min="0"
                step="0.5"
                className="input-control"
                value={benchParams.fee_rate_bps}
                onChange={(e) => updateBenchParam("fee_rate_bps", e.target.value)}
              />
            </label>
            <label className="form-field">
              <span className="form-label">Dev Seeds</span>
              <input
                type="text"
                className="input-control"
                value={
                  Array.isArray(benchParams.dev_seeds)
                    ? benchParams.dev_seeds.join(", ")
                    : benchParams.dev_seeds
                }
                onChange={(e) => updateBenchParam("dev_seeds", e.target.value)}
              />
            </label>
            <label className="form-field">
              <span className="form-label">Eval (OOS) Seeds</span>
              <input
                type="text"
                className="input-control"
                value={
                  Array.isArray(benchParams.eval_seeds)
                    ? benchParams.eval_seeds.join(", ")
                    : benchParams.eval_seeds
                }
                onChange={(e) => updateBenchParam("eval_seeds", e.target.value)}
              />
            </label>
          </div>
        ) : null}

        {!available ? (
          <p className="text-muted" style={{ margin: 0 }}>
            No persisted benchmark summary found yet. Click <strong>Run Fresh Benchmark</strong> above
            or run <code>scripts/run_benchmark.py</code>.
          </p>
        ) : (
          <Plot
            data={[
              {
                x: adaptiveAggs.map((a) => a.scenario),
                y: adaptiveAggs.map((a) => a.mean_pnl),
                type: "bar",
                name: "Adaptive",
                marker: { color: "#22d3ee" },
              },
              {
                x: baselineAggs.map((a) => a.scenario),
                y: baselineAggs.map((a) => a.mean_pnl),
                type: "bar",
                name: "Fixed Baseline",
                marker: { color: "#a78bfa" },
              },
            ]}
            layout={{
              autosize: true,
              height: 320,
              barmode: "group",
              paper_bgcolor: "rgba(0,0,0,0)",
              plot_bgcolor: "rgba(11, 18, 34, 0.55)",
              font: { color: "#94a3b8", size: 12 },
              margin: { l: 60, r: 20, t: 20, b: 45 },
              xaxis: { gridcolor: "rgba(148, 163, 184, 0.1)" },
              yaxis: { title: "Mean Total P&L ($)", gridcolor: "rgba(148, 163, 184, 0.1)" },
            }}
            config={{ responsive: true, displayModeBar: false }}
            style={{ width: "100%" }}
          />
        )}
      </section>

      {available && paired.length > 0 ? (
        <section className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Paired Comparisons (Adaptive − Fixed Baseline, 95% Student-t CI)</h2>
            <span className="badge badge--violet">Source: {benchmarks.source}</span>
          </div>
          <div className="terminal-table-wrap">
            <table className="terminal-table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>Seeds</th>
                  <th>Mean Diff ($)</th>
                  <th>95% CI Low</th>
                  <th>95% CI High</th>
                  <th>Wins (Adapt / Base)</th>
                  <th>Significant (95%)</th>
                </tr>
              </thead>
              <tbody className="mono">
                {paired.map((p) => (
                  <tr key={p.scenario}>
                    <td style={{ fontFamily: "var(--font-sans)" }}>{p.scenario}</td>
                    <td>{p.num_seeds}</td>
                    <td className={p.mean_pnl_diff >= 0 ? "text-positive" : "text-negative"}>
                      {p.mean_pnl_diff >= 0 ? "+" : ""}
                      {p.mean_pnl_diff.toFixed(2)}
                    </td>
                    <td>{p.paired_ci_95_low.toFixed(2)}</td>
                    <td>{p.paired_ci_95_high.toFixed(2)}</td>
                    <td>
                      {p.adaptive_wins} / {p.baseline_wins}
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          p.statistically_significant_95 ? "badge--positive" : "badge--warn"
                        }`}
                      >
                        {p.statistically_significant_95 ? "YES" : "NO"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {available && aggregates.length > 0 ? (
        <section className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">Aggregate Metrics ({activeSplit})</h2>
          </div>
          <div className="terminal-table-wrap">
            <table className="terminal-table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>Strategy</th>
                  <th>Mean P&amp;L</th>
                  <th>95% CI</th>
                  <th>Sharpe/Step</th>
                  <th>Worst DD</th>
                  <th>Fill Rate</th>
                  <th>Steps/s</th>
                </tr>
              </thead>
              <tbody className="mono">
                {aggregates.map((a) => (
                  <tr key={`${a.scenario}-${a.strategy_name}`}>
                    <td style={{ fontFamily: "var(--font-sans)" }}>{a.scenario}</td>
                    <td style={{ fontFamily: "var(--font-sans)" }}>
                      {strategyLabels[a.strategy_name] || a.strategy_name}
                    </td>
                    <td className={a.mean_pnl >= 0 ? "text-positive" : "text-negative"}>
                      {a.mean_pnl.toFixed(2)}
                    </td>
                    <td>
                      [{a.pnl_ci_95_low.toFixed(1)}, {a.pnl_ci_95_high.toFixed(1)}]
                    </td>
                    <td>
                      {a.mean_sharpe_per_step !== null
                        ? a.mean_sharpe_per_step.toFixed(4)
                        : "N/A"}
                    </td>
                    <td className="text-negative">{(a.worst_drawdown_pct * 100).toFixed(2)}%</td>
                    <td>{(a.mean_fill_rate * 100).toFixed(1)}%</td>
                    <td>{a.mean_steps_per_second.toFixed(1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </>
  );
}

