import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { formatApiError, isAbortError, marketMakerApi } from "../services/api";

const SimulationContext = createContext(null);

const RETRY_BACKOFF_MS = [1000, 2000, 4000, 8000, 15000];

export function SimulationProvider({ children }) {
  const [backendConfig, setBackendConfig] = useState(null);
  const [apiStatus, setApiStatus] = useState(null);
  const [simParams, setSimParamsState] = useState(null);
  const [benchParams, setBenchParamsState] = useState(null);
  const [selectedSessionId, setSelectedSessionId] = useState(null);

  const [apiOnline, setApiOnline] = useState(null);
  const [connectionState, setConnectionState] = useState("connecting");
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [benchmarkRunning, setBenchmarkRunning] = useState(false);
  const [error, setError] = useState(null);

  const [simulationStatus, setSimulationStatus] = useState(null);
  const [marketState, setMarketState] = useState(null);
  const [orderbook, setOrderbook] = useState(null);
  const [orders, setOrders] = useState([]);
  const [trades, setTrades] = useState([]);
  const [inventory, setInventory] = useState(null);
  const [risk, setRisk] = useState(null);
  const [analytics, setAnalytics] = useState(null);
  const [benchmarks, setBenchmarks] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [systemMetrics, setSystemMetrics] = useState(null);

  const mountedRef = useRef(true);
  const inFlightRef = useRef(false);
  const abortControllerRef = useRef(null);
  const retryTimerRef = useRef(null);
  const retryAttemptRef = useRef(0);
  const simParamsEditedRef = useRef(false);
  const benchParamsEditedRef = useRef(false);

  const setSimParams = useCallback((updater) => {
    simParamsEditedRef.current = true;
    setSimParamsState(updater);
  }, []);

  const setBenchParams = useCallback((updater) => {
    benchParamsEditedRef.current = true;
    setBenchParamsState(updater);
  }, []);

  const resetParamsToDefaults = useCallback(() => {
    if (backendConfig?.simulation_defaults) {
      simParamsEditedRef.current = false;
      setSimParamsState({ ...backendConfig.simulation_defaults });
    }
    if (backendConfig?.benchmark_defaults) {
      benchParamsEditedRef.current = false;
      setBenchParamsState({ ...backendConfig.benchmark_defaults });
    }
  }, [backendConfig]);

  const clearRetryTimer = useCallback(() => {
    if (retryTimerRef.current !== null) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
  }, []);

  const refreshAll = useCallback(
    async (explicitSessionId = selectedSessionId, options = {}) => {
      const { force = false, resetBackoff = false } = options;
      if (inFlightRef.current) {
        if (!force) {
          return;
        }
        abortControllerRef.current?.abort();
      }

      if (resetBackoff) {
        clearRetryTimer();
        retryAttemptRef.current = 0;
        if (mountedRef.current) {
          setRetryAttempt(0);
        }
      }

      const controller = new AbortController();
      abortControllerRef.current = controller;
      inFlightRef.current = true;
      const signal = controller.signal;

      try {
        await marketMakerApi.getHealth({ signal });
        if (!mountedRef.current || signal.aborted) return;
        clearRetryTimer();
        retryAttemptRef.current = 0;
        setRetryAttempt(0);
        setApiOnline(true);
        setConnectionState("online");
        setError(null);
      } catch (err) {
        if (!mountedRef.current || signal.aborted || isAbortError(err)) {
          return;
        }
        const nextAttempt = retryAttemptRef.current + 1;
        retryAttemptRef.current = nextAttempt;
        const delayMs =
          RETRY_BACKOFF_MS[Math.min(nextAttempt - 1, RETRY_BACKOFF_MS.length - 1)];

        setApiOnline(false);
        setRetryAttempt(nextAttempt);
        setConnectionState(nextAttempt <= RETRY_BACKOFF_MS.length ? "reconnecting" : "offline");
        setError(formatApiError(err));
        setLoading(false);

        clearRetryTimer();
        retryTimerRef.current = setTimeout(() => {
          if (mountedRef.current) {
            refreshAll(explicitSessionId, { force: false });
          }
        }, delayMs);
        return;
      } finally {
        if (abortControllerRef.current === controller) {
          inFlightRef.current = false;
        }
      }

      const sid = explicitSessionId || undefined;
      inFlightRef.current = true;
      try {
        const results = await Promise.allSettled([
          marketMakerApi.getStatus({ signal }),
          marketMakerApi.getConfig({ signal }),
          marketMakerApi.getSimulationStatus({ signal }),
          marketMakerApi.getMarketState(sid, { signal }),
          marketMakerApi.getOrderbook(12, { signal }),
          marketMakerApi.getOrders(sid, 250, { signal }),
          marketMakerApi.getTrades(sid, 500, { signal }),
          marketMakerApi.getInventory(sid, { signal }),
          marketMakerApi.getRisk(sid, { signal }),
          marketMakerApi.getAnalytics(sid, { signal }),
          marketMakerApi.getBenchmarks({ signal }),
          marketMakerApi.getSessions(50, { signal }),
          marketMakerApi.getSystemMetrics({ signal }),
        ]);

        if (!mountedRef.current || signal.aborted) return;

        const [
          statusRes,
          cfgRes,
          simRes,
          mktRes,
          obRes,
          ordRes,
          trdRes,
          invRes,
          riskRes,
          anaRes,
          benchRes,
          sessRes,
          sysRes,
        ] = results;

        if (statusRes.status === "fulfilled") setApiStatus(statusRes.value);
        if (cfgRes.status === "fulfilled" && cfgRes.value) {
          setBackendConfig(cfgRes.value);
          if (!simParamsEditedRef.current && cfgRes.value.simulation_defaults) {
            setSimParamsState({ ...cfgRes.value.simulation_defaults });
          }
          if (!benchParamsEditedRef.current && cfgRes.value.benchmark_defaults) {
            setBenchParamsState({ ...cfgRes.value.benchmark_defaults });
          }
        }
        if (simRes.status === "fulfilled") setSimulationStatus(simRes.value);
        if (mktRes.status === "fulfilled") setMarketState(mktRes.value);
        if (obRes.status === "fulfilled") setOrderbook(obRes.value);
        if (ordRes.status === "fulfilled") setOrders(ordRes.value?.orders || []);
        if (trdRes.status === "fulfilled") setTrades(trdRes.value?.trades || []);
        if (invRes.status === "fulfilled") setInventory(invRes.value);
        if (riskRes.status === "fulfilled") setRisk(riskRes.value);
        if (anaRes.status === "fulfilled") setAnalytics(anaRes.value);
        if (benchRes.status === "fulfilled") setBenchmarks(benchRes.value);
        if (sessRes.status === "fulfilled") setSessions(sessRes.value?.sessions || []);
        if (sysRes.status === "fulfilled") setSystemMetrics(sysRes.value);

        const firstRejected = results.find(
          (r) => r.status === "rejected" && !isAbortError(r.reason)
        );
        if (firstRejected) {
          setError(formatApiError(firstRejected.reason));
        }
        setLoading(false);
      } finally {
        if (abortControllerRef.current === controller) {
          inFlightRef.current = false;
        }
      }
    },
    [selectedSessionId, clearRetryTimer]
  );

  useEffect(() => {
    mountedRef.current = true;
    refreshAll(selectedSessionId, { force: true, resetBackoff: true });
    return () => {
      mountedRef.current = false;
      clearRetryTimer();
      abortControllerRef.current?.abort();
      inFlightRef.current = false;
    };
  }, [refreshAll, selectedSessionId, clearRetryTimer]);

  useEffect(() => {
    if (simulationStatus?.status !== "RUNNING") return undefined;
    const timer = setInterval(() => {
      if (!inFlightRef.current) {
        refreshAll(selectedSessionId, { force: false });
      }
    }, 600);
    return () => clearInterval(timer);
  }, [simulationStatus?.status, refreshAll, selectedSessionId]);

  const startSimulation = async () => {
    if (!simParams) return null;
    setSubmitting(true);
    setError(null);
    try {
      const payload = {
        ...simParams,
        seed: Number(simParams.seed),
        num_steps: Number(simParams.num_steps),
        quote_size: Number(simParams.quote_size),
        max_abs_inventory: Number(simParams.max_abs_inventory),
        step_delay_ms: simParams.run_in_background ? 15.0 : 0.0,
      };
      const resp = await marketMakerApi.startSimulation(payload);
      setSelectedSessionId(null);
      setSimulationStatus(resp);
      await refreshAll(null, { force: true, resetBackoff: true });
      return resp;
    } catch (err) {
      setError(formatApiError(err));
      return null;
    } finally {
      setSubmitting(false);
    }
  };

  const stopSimulation = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const resp = await marketMakerApi.stopSimulation();
      setSimulationStatus(resp);
      await refreshAll(selectedSessionId, { force: true });
      return resp;
    } catch (err) {
      setError(formatApiError(err));
      return null;
    } finally {
      setSubmitting(false);
    }
  };

  const runBenchmarks = async (overridePayload) => {
    const base = overridePayload || benchParams;
    if (!base) return null;
    setBenchmarkRunning(true);
    setError(null);
    try {
      const payload = {
        num_steps: Number(base.num_steps),
        fee_rate_bps: String(base.fee_rate_bps),
        dev_seeds: Array.isArray(base.dev_seeds)
          ? base.dev_seeds.map((s) => Number(s)).filter(Number.isFinite)
          : String(base.dev_seeds)
              .split(",")
              .map((s) => Number(s.trim()))
              .filter(Number.isFinite),
        eval_seeds: Array.isArray(base.eval_seeds)
          ? base.eval_seeds.map((s) => Number(s)).filter(Number.isFinite)
          : String(base.eval_seeds)
              .split(",")
              .map((s) => Number(s.trim()))
              .filter(Number.isFinite),
      };
      const res = await marketMakerApi.runBenchmarks(payload);
      setBenchmarks(res);
      return res;
    } catch (err) {
      setError(formatApiError(err));
      return null;
    } finally {
      setBenchmarkRunning(false);
    }
  };

  const selectSession = (sessionId) => {
    setSelectedSessionId(sessionId);
  };

  const resetToLatest = () => {
    setSelectedSessionId(null);
  };

  const manualRefresh = useCallback(
    (explicitSid = selectedSessionId) =>
      refreshAll(explicitSid, { force: true, resetBackoff: true }),
    [refreshAll, selectedSessionId]
  );

  const activeSessionId =
    selectedSessionId || marketState?.session_id || simulationStatus?.session_id || null;
  const isHistorical =
    Boolean(selectedSessionId) && selectedSessionId !== simulationStatus?.session_id;

  return (
    <SimulationContext.Provider
      value={{
        backendConfig,
        apiStatus,
        simParams,
        setSimParams,
        benchParams,
        setBenchParams,
        resetParamsToDefaults,
        selectedSessionId,
        activeSessionId,
        isHistorical,
        apiOnline,
        connectionState,
        retryAttempt,
        loading,
        submitting,
        benchmarkRunning,
        error,
        simulationStatus,
        marketState,
        orderbook,
        orders,
        trades,
        inventory,
        risk,
        analytics,
        benchmarks,
        sessions,
        systemMetrics,
        refreshAll: manualRefresh,
        startSimulation,
        stopSimulation,
        runBenchmarks,
        selectSession,
        resetToLatest,
      }}
    >
      {children}
    </SimulationContext.Provider>
  );
}

export function useSimulation() {
  const ctx = useContext(SimulationContext);
  if (!ctx) {
    throw new Error("useSimulation must be used inside SimulationProvider");
  }
  return ctx;
}
