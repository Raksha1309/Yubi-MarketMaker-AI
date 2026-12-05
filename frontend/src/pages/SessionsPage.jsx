import { useNavigate } from "react-router-dom";
import { Eye, History } from "lucide-react";
import { useSimulation } from "../context/SimulationContext";
import { PanelSkeleton } from "../components/Skeleton";

export default function SessionsPage() {
  const { sessions, activeSessionId, selectSession, resetToLatest, loading } = useSimulation();
  const navigate = useNavigate();

  if (loading && sessions.length === 0) {
    return <PanelSkeleton />;
  }

  const handleInspect = (sessionId) => {
    selectSession(sessionId);
    navigate("/");
  };

  return (
    <section className="glass-card">
      <div className="panel-header">
        <h2 className="panel-title">
          <History size={17} className="text-cyan" />
          <span>SQLite Persisted Simulation Sessions ({sessions.length})</span>
        </h2>
        <button type="button" className="btn-ghost" onClick={resetToLatest}>
          Switch to Latest Session
        </button>
      </div>

      {sessions.length === 0 ? (
        <p className="text-muted" style={{ margin: 0 }}>
          No sessions saved in SQLite yet. Run a simulation from the Overview page.
        </p>
      ) : (
        <div className="terminal-table-wrap">
          <table className="terminal-table">
            <thead>
              <tr>
                <th>Session ID</th>
                <th>Strategy</th>
                <th>Scenario</th>
                <th>Seed</th>
                <th>Steps</th>
                <th>Status</th>
                <th>Total P&amp;L</th>
                <th>Fill Rate</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody className="mono">
              {sessions.map((s) => {
                const pnl = s.metrics?.total_pnl ?? null;
                const pnlNum = pnl !== null ? Number(pnl) : null;
                const fill = s.metrics?.fill_rate ?? null;
                const isSelected = s.session_id === activeSessionId;
                const statusBadge =
                  s.status === "COMPLETED"
                    ? "badge--positive"
                    : s.status === "STOPPED" || s.status === "FAILED"
                    ? "badge--negative"
                    : s.status === "RUNNING"
                    ? "badge--cyan"
                    : "badge--warn";
                return (
                  <tr key={s.session_id} className={isSelected ? "row--active" : ""}>
                    <td>{s.session_id}</td>
                    <td style={{ fontFamily: "var(--font-sans)" }}>{s.strategy_name}</td>
                    <td style={{ fontFamily: "var(--font-sans)" }}>{s.scenario}</td>
                    <td>{s.seed}</td>
                    <td>
                      {s.steps_completed}/{s.num_steps}
                    </td>
                    <td>
                      <span className={`badge ${statusBadge}`}>{s.status}</span>
                    </td>
                    <td
                      className={
                        pnlNum === null
                          ? "text-muted"
                          : pnlNum >= 0
                          ? "text-positive"
                          : "text-negative"
                      }
                    >
                      {pnlNum !== null
                        ? `${pnlNum >= 0 ? "+" : "-"}$${Math.abs(pnlNum).toFixed(2)}`
                        : "—"}
                    </td>
                    <td>{fill !== null ? `${(Number(fill) * 100).toFixed(1)}%` : "—"}</td>
                    <td>
                      <button
                        type="button"
                        className="btn-ghost"
                        onClick={() => handleInspect(s.session_id)}
                      >
                        <Eye size={13} />
                        <span>{isSelected ? "Active" : "Inspect"}</span>
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

