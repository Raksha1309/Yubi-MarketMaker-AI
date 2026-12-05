import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SimulationProvider, useSimulation } from "../context/SimulationContext";
import { marketMakerApi } from "../services/api";

function Probe() {
  const { apiOnline, connectionState, retryAttempt, systemMetrics, loading } = useSimulation();
  return (
    <div>
      <span data-testid="loading">{String(loading)}</span>
      <span data-testid="online">{String(apiOnline)}</span>
      <span data-testid="state">{connectionState}</span>
      <span data-testid="retry">{retryAttempt}</span>
      <span data-testid="req-count">{systemMetrics?.api?.api_request_count ?? "none"}</span>
    </div>
  );
}

function mockHealthyEndpoints(reqCount = 12) {
  vi.spyOn(marketMakerApi, "getHealth").mockResolvedValue({ status: "ok" });
  vi.spyOn(marketMakerApi, "getStatus").mockResolvedValue({
    environment: "development",
    simulation_only: true,
  });
  vi.spyOn(marketMakerApi, "getConfig").mockResolvedValue({
    strategies: [{ id: "adaptive", label: "Adaptive" }],
    scenarios: ["NORMAL"],
    simulation_defaults: { strategy_name: "adaptive", scenario: "NORMAL", num_steps: 200 },
    benchmark_defaults: { num_steps: 150, fee_rate_bps: "1.0", dev_seeds: [11], eval_seeds: [101] },
    limits: { max_num_steps: 10000 },
  });
  vi.spyOn(marketMakerApi, "getSimulationStatus").mockResolvedValue({ status: "IDLE" });
  vi.spyOn(marketMakerApi, "getMarketState").mockResolvedValue({ has_data: false });
  vi.spyOn(marketMakerApi, "getOrderbook").mockResolvedValue({ has_data: false, bids: [], asks: [] });
  vi.spyOn(marketMakerApi, "getOrders").mockResolvedValue({ orders: [] });
  vi.spyOn(marketMakerApi, "getTrades").mockResolvedValue({ trades: [] });
  vi.spyOn(marketMakerApi, "getInventory").mockResolvedValue({ history: [] });
  vi.spyOn(marketMakerApi, "getRisk").mockResolvedValue({ has_data: false, history: [] });
  vi.spyOn(marketMakerApi, "getAnalytics").mockResolvedValue({ has_data: false });
  vi.spyOn(marketMakerApi, "getBenchmarks").mockResolvedValue({ available: false });
  vi.spyOn(marketMakerApi, "getSessions").mockResolvedValue({ sessions: [] });
  vi.spyOn(marketMakerApi, "getSystemMetrics").mockResolvedValue({
    api: { api_request_count: reqCount, http_error_count: 0, api_latency_ms: { p50: 1.2, p95: 3.4 } },
    database: { batch_size: 50, batch_flush_count: 2, avg_batch_write_ms: 1.5, transaction_failure_count: 0 },
    simulation: {},
  });
}

describe("SimulationContext reliability & polling lifecycle", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("recovers from backend outage using exponential backoff", async () => {
    mockHealthyEndpoints(25);
    const healthSpy = vi
      .spyOn(marketMakerApi, "getHealth")
      .mockRejectedValueOnce(new Error("Connection refused"))
      .mockResolvedValue({ status: "ok" });

    await act(async () => {
      render(
        <SimulationProvider>
          <Probe />
        </SimulationProvider>
      );
    });

    expect(screen.getByTestId("online").textContent).toBe("false");
    expect(screen.getByTestId("state").textContent).toBe("reconnecting");
    expect(screen.getByTestId("retry").textContent).toBe("1");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });

    expect(healthSpy).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("online").textContent).toBe("true");
    expect(screen.getByTestId("state").textContent).toBe("online");
    expect(screen.getByTestId("retry").textContent).toBe("0");
    expect(screen.getByTestId("req-count").textContent).toBe("25");
  });

  it("aborts in-flight requests cleanly on unmount", async () => {
    let capturedSignal = null;
    vi.spyOn(marketMakerApi, "getHealth").mockImplementation(({ signal }) => {
      capturedSignal = signal;
      return new Promise(() => {});
    });

    const { unmount } = render(
      <SimulationProvider>
        <Probe />
      </SimulationProvider>
    );

    expect(capturedSignal).not.toBeNull();
    expect(capturedSignal.aborted).toBe(false);
    unmount();
    expect(capturedSignal.aborted).toBe(true);
  });
});

