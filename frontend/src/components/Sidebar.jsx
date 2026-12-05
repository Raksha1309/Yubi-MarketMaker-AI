import { NavLink } from "react-router-dom";
import {
  Activity,
  BarChart3,
  BookOpen,
  History,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  ShieldAlert,
  Terminal,
  X,
} from "lucide-react";
import { useSimulation } from "../context/SimulationContext";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/orderbook", label: "Order Book & Quotes", icon: BookOpen },
  { to: "/risk", label: "Risk & Toxicity", icon: ShieldAlert },
  { to: "/analytics", label: "Analytics & P&L", icon: Activity },
  { to: "/benchmarks", label: "Benchmarks", icon: BarChart3 },
  { to: "/sessions", label: "Session History", icon: History },
];

export default function Sidebar({ isOpen, onClose, isCollapsed = false, onToggleCollapse }) {
  const { simulationStatus, sessions, isHistorical, apiStatus } = useSimulation();
  const status = simulationStatus?.status || "IDLE";
  const lifecycleText = isHistorical ? "Viewing Archive" : `Lifecycle: ${status}`;
  const modeLabel =
    apiStatus?.simulation_only === false
      ? `Live (${apiStatus?.environment || "runtime"})`
      : `Simulation Only · ${apiStatus?.environment || "connecting"}`;

  return (
    <>
      <div
        className={`sidebar-backdrop ${isOpen ? "sidebar-backdrop--open" : ""}`}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        className={`sidebar ${isOpen ? "sidebar--open" : ""} ${
          isCollapsed ? "sidebar--collapsed" : ""
        }`.trim()}
        aria-label="Primary Navigation"
      >
        <div className="sidebar-top">
          <div className="sidebar-brand">
            <div className="sidebar-brand-icon" title="Yubi MarketMaker AI">
              <Terminal size={18} />
            </div>
            <div className="sidebar-brand-copy">
              <div className="sidebar-brand-title">Yubi MarketMaker AI</div>
              <div className="sidebar-brand-sub">Problem 3 · Quant Terminal</div>
            </div>
            {onToggleCollapse ? (
              <button
                type="button"
                className="sidebar-collapse-btn"
                onClick={onToggleCollapse}
                aria-label={isCollapsed ? "Expand sidebar" : "Collapse sidebar"}
                aria-expanded={!isCollapsed}
                title={isCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              >
                {isCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
              </button>
            ) : null}
            <button
              type="button"
              className="header-menu-btn"
              onClick={onClose}
              aria-label="Close navigation menu"
            >
              <X size={16} />
            </button>
          </div>

          <div className="sidebar-section-label">Terminal Views</div>
          <nav className="sidebar-nav">
            {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                onClick={onClose}
                title={isCollapsed ? label : undefined}
                aria-label={label}
                className={({ isActive }) =>
                  `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
                }
              >
                <span className="sidebar-link-main">
                  <Icon size={17} />
                  <span className="sidebar-link-label">{label}</span>
                </span>
                {to === "/sessions" && sessions.length > 0 ? (
                  <span className="badge badge--cyan mono sidebar-count-pill">
                    {sessions.length}
                  </span>
                ) : null}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="sidebar-footer">
          <div
            className={`badge ${
              status === "RUNNING"
                ? "badge--cyan"
                : isHistorical
                ? "badge--warn"
                : "badge--positive"
            }`}
            title={lifecycleText}
          >
            <span className="status-dot" />
            <span className="sidebar-footer-text">{lifecycleText}</span>
          </div>
          <div className="badge badge--warn" title={modeLabel}>
            <span className="status-dot" />
            <span className="sidebar-footer-text">{modeLabel}</span>
          </div>
        </div>
      </aside>
    </>
  );
}
