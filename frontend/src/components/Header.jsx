import {
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  RotateCcw,
  Server,
} from "lucide-react";
import { API_DISPLAY_TARGET } from "../services/api";
import { useSimulation } from "../context/SimulationContext";

export default function Header({
  title,
  subtitle,
  onMenuOpen,
  isSidebarCollapsed = false,
  onToggleSidebar,
}) {
  const {
    apiStatus,
    apiOnline,
    connectionState,
    retryAttempt,
    loading,
    activeSessionId,
    isHistorical,
    refreshAll,
    resetToLatest,
  } = useSimulation();

  const badgeClass =
    apiOnline === true
      ? "badge--positive"
      : connectionState === "reconnecting"
      ? "badge--warn"
      : apiOnline === null
      ? "badge--cyan"
      : "badge--negative";

  const statusText =
    apiOnline === true
      ? "FastAPI Connected"
      : connectionState === "reconnecting"
      ? `Reconnecting (#${retryAttempt})`
      : apiOnline === null
      ? "Connecting..."
      : "FastAPI Offline";

  return (
    <header className="terminal-header">
      <div className="header-left">
        <button
          type="button"
          className="header-menu-btn"
          onClick={onMenuOpen}
          aria-label="Open navigation menu"
        >
          <Menu size={18} />
        </button>
        {onToggleSidebar ? (
          <button
            type="button"
            className="header-collapse-btn"
            onClick={onToggleSidebar}
            aria-label={isSidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!isSidebarCollapsed}
            title={isSidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {isSidebarCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
          </button>
        ) : null}
        <div style={{ minWidth: 0 }}>
          <h1 className="header-title">{title}</h1>
          <p className="header-subtitle">{subtitle}</p>
        </div>
      </div>

      <div className="header-right">
        <span
          className="badge badge--violet mono"
          title={
            apiStatus?.database_name
              ? `Target: ${API_DISPLAY_TARGET} · DB: ${apiStatus.database_name}`
              : "Backend Target"
          }
        >
          <Server size={12} />
          <span>{API_DISPLAY_TARGET}</span>
        </span>

        {activeSessionId ? (
          <span className={`badge mono ${isHistorical ? "badge--warn" : "badge--cyan"}`}>
            <span>{isHistorical ? "Archive:" : "Session:"}</span>
            <span>{activeSessionId}</span>
          </span>
        ) : null}

        <span className={`badge ${badgeClass}`}>
          <span className="status-dot" />
          <span>{statusText}</span>
        </span>

        {isHistorical ? (
          <button
            type="button"
            className="btn-ghost"
            onClick={resetToLatest}
            title="Switch back to latest live session"
          >
            <RotateCcw size={13} />
            <span>Latest</span>
          </button>
        ) : null}

        <button
          type="button"
          className="btn-ghost"
          onClick={() => refreshAll()}
          disabled={loading}
          title="Refresh telemetry from FastAPI"
        >
          <RefreshCw size={13} />
          <span>{apiOnline === false ? "Retry" : "Refresh"}</span>
        </button>
      </div>
    </header>
  );
}
