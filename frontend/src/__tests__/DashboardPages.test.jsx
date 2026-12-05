import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import ErrorBoundary from "../components/ErrorBoundary";
import Header from "../components/Header";
import Sidebar from "../components/Sidebar";
import AnalyticsPage from "../pages/AnalyticsPage";
import Overview from "../pages/Overview";

vi.mock("react-plotly.js", () => ({
  default: () => <div data-testid="mock-plotly" />,
}));

const mockContextValue = {
  backendConfig: {
    strategies: [
      { id: "adaptive", label: "Adaptive (Avellaneda-Stoikov + Risk)" },
      { id: "fixed_baseline", label: "Fixed-Spread Baseline" },
    ],
    scenarios: ["NORMAL", "TRENDING", "HIGH_VOLATILITY", "TOXIC_ORDER_FLOW", "STRESS_MARKET"],
    limits: { min_num_steps: 1, max_num_steps: 10000, max_quote_size: 1000, max_abs_inventory: 100000 },
  },
  apiStatus: { environment: "development", simulation_only: true },
  simParams: {
    strategy_name: "adaptive",
    scenario: "NORMAL",
    seed: 42,
    num_steps: 200,
    fee_rate_bps: "1.0",
    base_half_spread: "0.08",
    quote_size: 10,
    risk_aversion: "0.15",
    volatility_multiplier: "0.50",
    max_abs_inventory: 100,
    max_loss_limit: "1000.00",
    initial_capital: "10000.00",
    run_in_background: false,
  },
  setSimParams: vi.fn(),
  resetParamsToDefaults: vi.fn(),
  benchParams: { num_steps: 150, fee_rate_bps: "1.0", dev_seeds: [11, 22], eval_seeds: [101, 202] },
  setBenchParams: vi.fn(),
  selectedSessionId: null,
  activeSessionId: null,
  isHistorical: false,
  apiOnline: true,
  connectionState: "online",
  retryAttempt: 0,
  loading: false,
  submitting: false,
  benchmarkRunning: false,
  error: null,
  simulationStatus: { status: "IDLE", steps_completed: 0, num_steps: 0 },
  marketState: { has_data: false },
  orderbook: null,
  orders: [],
  trades: [],
  inventory: { history: [] },
  risk: { has_data: false, history: [] },
  analytics: null,
  benchmarks: null,
  sessions: [],
  systemMetrics: {
    environment: "production",
    api: {
      api_request_count: 14,
      http_error_count: 0,
      api_latency_ms: { p50: 1.4, p95: 4.2 },
      process_memory_mb: 78.5,
    },
    database: {
      batch_size: 50,
      batch_flush_count: 3,
      avg_batch_write_ms: 2.1,
      transaction_failure_count: 0,
    },
    simulation: {
      last_simulation_steps_per_second: 840.2,
    },
  },
  refreshAll: vi.fn(),
  startSimulation: vi.fn(),
  stopSimulation: vi.fn(),
  runBenchmarks: vi.fn(),
  selectSession: vi.fn(),
  resetToLatest: vi.fn(),
};

let currentMock = { ...mockContextValue };

vi.mock("../context/SimulationContext", () => ({
  useSimulation: () => currentMock,
}));

describe("Stage 8D/8E React Dashboard Components", () => {
  it("renders Header reconnection badge and Retry button when offline", () => {
    currentMock = {
      ...mockContextValue,
      apiOnline: false,
      connectionState: "reconnecting",
      retryAttempt: 2,
    };

    render(
      <MemoryRouter>
        <Header title="Terminal Overview" subtitle="Test" onMenuOpen={vi.fn()} />
      </MemoryRouter>
    );

    expect(screen.getByText("Reconnecting (#2)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
  });

  it("shows loading skeletons and explicit empty states on Overview", () => {
    currentMock = { ...mockContextValue, loading: true };
    const { rerender } = render(<Overview />);
    expect(screen.getByLabelText("Loading performance KPIs")).toBeInTheDocument();

    currentMock = { ...mockContextValue, loading: false };
    rerender(<Overview />);
    expect(screen.getByText("No Simulation Data Recorded Yet")).toBeInTheDocument();
  });

  it("renders real observed backend system telemetry on AnalyticsPage", () => {
    currentMock = { ...mockContextValue };
    render(<AnalyticsPage />);
    expect(screen.getByText(/Observed System Telemetry & Persistence/i)).toBeInTheDocument();
    expect(screen.getByText(/78\.5 MB/)).toBeInTheDocument();
    expect(screen.getByText(/840\.2 steps\/s/)).toBeInTheDocument();
  });

  it("catches component exceptions in ErrorBoundary and supports recovery", () => {
    const consoleErr = vi.spyOn(console, "error").mockImplementation(() => {});
    let shouldThrow = true;
    function Bomb() {
      if (shouldThrow) throw new Error("Simulated chart crash");
      return <div>Recovered Panel</div>;
    }

    const { rerender } = render(
      <ErrorBoundary>
        <Bomb />
      </ErrorBoundary>
    );

    expect(screen.getByText("Terminal View Recovery")).toBeInTheDocument();
    expect(screen.getByText(/Simulated chart crash/)).toBeInTheDocument();

    shouldThrow = false;
    fireEvent.click(screen.getByRole("button", { name: /Recover View/i }));
    rerender(
      <ErrorBoundary>
        <Bomb />
      </ErrorBoundary>
    );
    expect(screen.getByText("Recovered Panel")).toBeInTheDocument();
    consoleErr.mockRestore();
  });

  it("renders Sidebar in expanded and collapsed states and triggers collapse callback", () => {
    currentMock = { ...mockContextValue };
    const onToggle = vi.fn();

    const { rerender } = render(
      <MemoryRouter>
        <Sidebar isOpen={false} onClose={vi.fn()} isCollapsed={false} onToggleCollapse={onToggle} />
      </MemoryRouter>
    );

    const aside = screen.getByLabelText("Primary Navigation");
    expect(aside).not.toHaveClass("sidebar--collapsed");

    const collapseBtn = screen.getByRole("button", { name: /Collapse sidebar/i });
    expect(collapseBtn).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(collapseBtn);
    expect(onToggle).toHaveBeenCalledTimes(1);

    rerender(
      <MemoryRouter>
        <Sidebar isOpen={false} onClose={vi.fn()} isCollapsed={true} onToggleCollapse={onToggle} />
      </MemoryRouter>
    );
    expect(aside).toHaveClass("sidebar--collapsed");
    expect(screen.getByRole("button", { name: /Expand sidebar/i })).toHaveAttribute(
      "aria-expanded",
      "false"
    );
  });

  it("styles INVENTORY_LIMIT badge as negative rather than positive on Overview", () => {
    currentMock = {
      ...mockContextValue,
      marketState: { has_data: true },
      inventory: {
        current: { inventory: 100, equity: "9779.92", total_pnl: "-220.08", cumulative_fees: "2.64" },
        history: [{ step: 1, equity: "9779.92", mark_price: "100.00" }],
      },
      risk: {
        has_data: true,
        current_decision: {
          primary_action: "CANCEL_QUOTES",
          limit_status: "INVENTORY_LIMIT",
          kill_switch_active: false,
          toxicity_score: "0.175",
        },
        history: [{ step: 1, reservation_price: "99.85" }],
      },
    };

    render(<Overview />);
    const limitBadge = screen.getByText("INVENTORY_LIMIT");
    expect(limitBadge).toHaveClass("badge--negative");
    expect(limitBadge).not.toHaveClass("badge--positive");
  });
});

