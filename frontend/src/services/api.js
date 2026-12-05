import axios from "axios";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/+$/, "") || "";

export const API_DISPLAY_TARGET =
  API_BASE_URL ||
  import.meta.env.VITE_API_PROXY_TARGET ||
  (typeof window !== "undefined" ? window.location.origin : "");

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 30000,
  headers: {
    "Content-Type": "application/json",
  },
});

export function isAbortError(err) {
  return (
    Boolean(axios.isCancel?.(err)) ||
    err?.code === "ERR_CANCELED" ||
    err?.name === "CanceledError" ||
    err?.name === "AbortError"
  );
}

export function formatApiError(err) {
  if (isAbortError(err)) {
    return "";
  }
  if (err?.response?.data?.detail) {
    return typeof err.response.data.detail === "string"
      ? err.response.data.detail
      : JSON.stringify(err.response.data.detail);
  }
  return err?.message || "Failed to communicate with FastAPI backend.";
}

/**
 * Typed endpoint wrappers matching the existing FastAPI backend contract.
 * No trading or risk logic is computed in JavaScript.
 */
export const marketMakerApi = {
  getHealth: (options = {}) =>
    apiClient.get("/health", { signal: options.signal }).then((r) => r.data),
  getReady: (options = {}) =>
    apiClient.get("/ready", { signal: options.signal }).then((r) => r.data),
  getStatus: (options = {}) =>
    apiClient.get("/api/status", { signal: options.signal }).then((r) => r.data),
  getConfig: (options = {}) =>
    apiClient.get("/api/config", { signal: options.signal }).then((r) => r.data),
  getSystemMetrics: (options = {}) =>
    apiClient.get("/api/system/metrics", { signal: options.signal }).then((r) => r.data),
  startSimulation: (payload, options = {}) =>
    apiClient
      .post("/api/simulation/start", payload, { signal: options.signal })
      .then((r) => r.data),
  stopSimulation: (options = {}) =>
    apiClient.post("/api/simulation/stop", null, { signal: options.signal }).then((r) => r.data),
  getSimulationStatus: (options = {}) =>
    apiClient.get("/api/simulation/status", { signal: options.signal }).then((r) => r.data),
  getMarketState: (sessionId, options = {}) =>
    apiClient
      .get("/api/market/state", {
        params: sessionId ? { session_id: sessionId } : {},
        signal: options.signal,
      })
      .then((r) => r.data),
  getOrderbook: (levels = 10, options = {}) =>
    apiClient
      .get("/api/orderbook", { params: { levels }, signal: options.signal })
      .then((r) => r.data),
  getOrders: (sessionId, limit = 200, options = {}) =>
    apiClient
      .get("/api/orders", {
        params: { ...(sessionId ? { session_id: sessionId } : {}), limit },
        signal: options.signal,
      })
      .then((r) => r.data),
  getTrades: (sessionId, limit = 500, options = {}) =>
    apiClient
      .get("/api/trades", {
        params: { ...(sessionId ? { session_id: sessionId } : {}), limit },
        signal: options.signal,
      })
      .then((r) => r.data),
  getInventory: (sessionId, options = {}) =>
    apiClient
      .get("/api/inventory", {
        params: sessionId ? { session_id: sessionId } : {},
        signal: options.signal,
      })
      .then((r) => r.data),
  getRisk: (sessionId, options = {}) =>
    apiClient
      .get("/api/risk", {
        params: sessionId ? { session_id: sessionId } : {},
        signal: options.signal,
      })
      .then((r) => r.data),
  getAnalytics: (sessionId, options = {}) =>
    apiClient
      .get("/api/analytics", {
        params: sessionId ? { session_id: sessionId } : {},
        signal: options.signal,
      })
      .then((r) => r.data),
  getBenchmarks: (options = {}) =>
    apiClient.get("/api/benchmarks", { signal: options.signal }).then((r) => r.data),
  runBenchmarks: (payload, options = {}) =>
    apiClient
      .post("/api/benchmarks/run", payload, { timeout: 120000, signal: options.signal })
      .then((r) => r.data),
  getSessions: (limit = 50, options = {}) =>
    apiClient
      .get("/api/sessions", { params: { limit }, signal: options.signal })
      .then((r) => r.data),
  getSessionDetail: (sessionId, options = {}) =>
    apiClient
      .get(`/api/sessions/${sessionId}`, { signal: options.signal })
      .then((r) => r.data),
};
