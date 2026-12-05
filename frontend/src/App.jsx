import { useEffect, useState } from "react";
import { BrowserRouter, Route, Routes, useLocation } from "react-router-dom";
import ErrorBoundary from "./components/ErrorBoundary";
import Header from "./components/Header";
import Sidebar from "./components/Sidebar";
import { SimulationProvider } from "./context/SimulationContext";
import AnalyticsPage from "./pages/AnalyticsPage";
import BenchmarksPage from "./pages/BenchmarksPage";
import OrderBookPage from "./pages/OrderBookPage";
import Overview from "./pages/Overview";
import RiskPage from "./pages/RiskPage";
import SessionsPage from "./pages/SessionsPage";

const ROUTE_META = {
  "/": {
    title: "Terminal Overview",
    subtitle: "Adversarial Market-Making Agent · Problem Statement 3",
  },
  "/orderbook": {
    title: "Order Book & Live Quotes",
    subtitle: "Limit Order Book depth, quote comparison, orders, and executions",
  },
  "/risk": {
    title: "Risk Monitor & Adverse Selection",
    subtitle: "Inventory limits, kill switch, markouts, and flow toxicity",
  },
  "/analytics": {
    title: "Performance Analytics & P&L",
    subtitle: "Equity curves, drawdowns, spreads, latency, and CSV exports",
  },
  "/benchmarks": {
    title: "Multi-Scenario Benchmarks",
    subtitle: "Baseline vs. Adaptive statistical evaluation across regimes",
  },
  "/sessions": {
    title: "SQLite Session History",
    subtitle: "Inspect persisted simulation runs from SQLite",
  },
};

function AppShell() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem("mm_sidebar_collapsed") === "true";
    } catch {
      return false;
    }
  });
  const location = useLocation();
  const meta = ROUTE_META[location.pathname] || ROUTE_META["/"];

  const handleToggleCollapse = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem("mm_sidebar_collapsed", String(next));
      } catch {
        // Ignore storage restriction errors.
      }
      return next;
    });
  };

  useEffect(() => {
    const timer = setTimeout(() => {
      window.dispatchEvent(new Event("resize"));
    }, 200);
    return () => clearTimeout(timer);
  }, [sidebarCollapsed]);

  return (
    <div className={`app-shell ${sidebarCollapsed ? "app-shell--collapsed" : ""}`}>
      <Sidebar
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        isCollapsed={sidebarCollapsed}
        onToggleCollapse={handleToggleCollapse}
      />
      <div className="app-main">
        <Header
          title={meta.title}
          subtitle={meta.subtitle}
          onMenuOpen={() => setSidebarOpen(true)}
          isSidebarCollapsed={sidebarCollapsed}
          onToggleSidebar={handleToggleCollapse}
        />
        <main className="app-content">
          <ErrorBoundary key={location.pathname}>
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/orderbook" element={<OrderBookPage />} />
              <Route path="/risk" element={<RiskPage />} />
              <Route path="/analytics" element={<AnalyticsPage />} />
              <Route path="/benchmarks" element={<BenchmarksPage />} />
              <Route path="/sessions" element={<SessionsPage />} />
            </Routes>
          </ErrorBoundary>
        </main>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <SimulationProvider>
        <AppShell />
      </SimulationProvider>
    </BrowserRouter>
  );
}
