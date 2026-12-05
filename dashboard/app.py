"""Dark-themed Streamlit quantitative trading terminal consuming FastAPI telemetry."""

from __future__ import annotations

import os
from typing import Any

import httpx
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

DEFAULT_API_URL = os.environ.get("MM_API_URL", "http://127.0.0.1:8000")

_DARK_LAYOUT = dict(
    template="plotly_dark",
    paper_bgcolor="#0B0F19",
    plot_bgcolor="#111827",
    font=dict(color="#E6EDF7"),
    margin=dict(l=30, r=20, t=45, b=30),
)


class ApiClientError(RuntimeError):
    """Raised when the FastAPI backend is unreachable or returns an error status."""


class MarketMakerApiClient:
    """Thin HTTP client wrapping all FastAPI endpoints without duplicating domain logic."""

    def __init__(self, base_url: str = DEFAULT_API_URL, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                response = client.request(method, url, params=params, json=json_body)
        except httpx.HTTPError as exc:
            raise ApiClientError(
                f"Cannot reach FastAPI server at {self.base_url}: {exc}"
            ) from exc

        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except Exception:
                detail = response.text
            raise ApiClientError(f"API error {response.status_code} on {path}: {detail}")

        return dict(response.json())

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/api/status")

    def start_simulation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/simulation/start", json_body=payload)

    def stop_simulation(self) -> dict[str, Any]:
        return self._request("POST", "/api/simulation/stop")

    def simulation_status(self) -> dict[str, Any]:
        return self._request("GET", "/api/simulation/status")

    def market_state(self, session_id: str | None = None) -> dict[str, Any]:
        params = {"session_id": session_id} if session_id else None
        return self._request("GET", "/api/market/state", params=params)

    def orderbook(self, levels: int = 10) -> dict[str, Any]:
        return self._request("GET", "/api/orderbook", params={"levels": levels})

    def orders(self, session_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if session_id:
            params["session_id"] = session_id
        return self._request("GET", "/api/orders", params=params)

    def trades(self, session_id: str | None = None, limit: int = 500) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if session_id:
            params["session_id"] = session_id
        return self._request("GET", "/api/trades", params=params)

    def inventory(self, session_id: str | None = None) -> dict[str, Any]:
        params = {"session_id": session_id} if session_id else None
        return self._request("GET", "/api/inventory", params=params)

    def risk(self, session_id: str | None = None) -> dict[str, Any]:
        params = {"session_id": session_id} if session_id else None
        return self._request("GET", "/api/risk", params=params)

    def analytics(self, session_id: str | None = None) -> dict[str, Any]:
        params = {"session_id": session_id} if session_id else None
        return self._request("GET", "/api/analytics", params=params)

    def benchmarks(self) -> dict[str, Any]:
        return self._request("GET", "/api/benchmarks")

    def run_benchmarks(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/benchmarks/run", json_body=payload)

    def sessions(self, limit: int = 50) -> dict[str, Any]:
        return self._request("GET", "/api/sessions", params={"limit": limit})

    def session_detail(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/sessions/{session_id}")


def _to_float(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_steps_dataframe(
    inventory_history: list[dict[str, Any]],
    risk_history: list[dict[str, Any]],
    market_history: list[dict[str, Any]],
) -> pd.DataFrame:
    """Merge API-returned time-series tables into a clean display DataFrame."""
    if not inventory_history:
        return pd.DataFrame()
    inv_df = pd.DataFrame(inventory_history)
    for col in ("mark_price", "cash", "realized_pnl", "unrealized_pnl", "total_pnl", "equity", "gross_exposure", "inventory_utilization", "cumulative_fees"):
        if col in inv_df.columns:
            inv_df[col] = pd.to_numeric(inv_df[col], errors="coerce")

    if "equity" in inv_df.columns and not inv_df.empty:
        peak = inv_df["equity"].cummax()
        inv_df["drawdown_pct"] = ((peak - inv_df["equity"]) / peak.replace(0, pd.NA)).fillna(0.0) * 100.0

    if risk_history:
        risk_df = pd.DataFrame(risk_history)[
            [
                c
                for c in (
                    "step",
                    "primary_action",
                    "limit_status",
                    "toxicity_score",
                    "quoted_bid",
                    "quoted_ask",
                    "quoted_spread",
                    "reservation_price",
                    "kill_switch_active",
                )
                if c in risk_history[0]
            ]
        ]
        for col in ("toxicity_score", "quoted_bid", "quoted_ask", "quoted_spread", "reservation_price"):
            if col in risk_df.columns:
                risk_df[col] = pd.to_numeric(risk_df[col], errors="coerce")
        inv_df = inv_df.merge(risk_df, on="step", how="left")

    if market_history:
        mkt_df = pd.DataFrame(market_history)[
            [c for c in ("step", "regime", "volatility") if c in market_history[0]]
        ]
        inv_df = inv_df.merge(mkt_df, on="step", how="left")

    return inv_df


def _inject_terminal_css() -> None:
    st.markdown(
        """
        <style>
        .stApp { background-color: #0B0F19; color: #E6EDF7; }
        div[data-testid="stMetric"] {
            background-color: #131A2A;
            border: 1px solid #1F293D;
            border-radius: 8px;
            padding: 10px 14px;
        }
        .status-banner {
            padding: 10px 16px;
            border-radius: 8px;
            border: 1px solid #26324A;
            background-color: #131A2A;
            margin-bottom: 12px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_dashboard() -> None:
    """Main Streamlit terminal entrypoint."""
    st.set_page_config(
        page_title="Yubi MarketMaker AI — Quant Terminal",
        page_icon="📈",
        layout="wide",
    )
    _inject_terminal_css()

    if "selected_session_id" not in st.session_state:
        st.session_state.selected_session_id = None

    with st.sidebar:
        st.title("Yubi MarketMaker AI")
        st.caption("Problem Statement 3 — Adversarial Market-Making Simulator (No Live Trading)")

        api_url = st.text_input("FastAPI Endpoint", value=DEFAULT_API_URL)
        client = MarketMakerApiClient(base_url=api_url)

        try:
            client.health()
            st.success("API Connected")
        except ApiClientError as exc:
            st.error(str(exc))
            st.code("uvicorn marketmaker.api.routes:app --host 127.0.0.1 --port 8000", language="bash")
            st.stop()

        st.divider()
        st.subheader("Simulation Controls")
        strategy_name = st.selectbox("Strategy", options=["adaptive", "fixed_baseline"], index=0)
        scenario = st.selectbox(
            "Market Scenario",
            options=["NORMAL", "TRENDING", "HIGH_VOLATILITY", "TOXIC_ORDER_FLOW", "STRESS_MARKET"],
            index=0,
        )
        col_s1, col_s2 = st.columns(2)
        seed = col_s1.number_input("Seed", min_value=0, value=42, step=1)
        num_steps = col_s2.number_input("Steps", min_value=10, max_value=2000, value=200, step=50)

        col_s3, col_s4 = st.columns(2)
        fee_bps = col_s3.number_input("Fee (bps)", min_value=0.0, max_value=50.0, value=1.0, step=0.5)
        base_half_spread = col_s4.number_input("Base Half-Spread", min_value=0.01, max_value=5.0, value=0.08, step=0.01)

        col_s5, col_s6 = st.columns(2)
        quote_size = col_s5.number_input("Quote Size", min_value=1, max_value=200, value=10, step=1)
        max_inv = col_s6.number_input("Max Abs Inv", min_value=10, max_value=5000, value=100, step=10)

        col_s7, col_s8 = st.columns(2)
        risk_aversion = col_s7.number_input("Gamma (Skew)", min_value=0.01, max_value=5.0, value=0.15, step=0.05)
        vol_mult = col_s8.number_input("Vol Mult", min_value=0.0, max_value=5.0, value=0.50, step=0.10)

        max_loss = st.number_input("Max Loss Limit ($)", min_value=10.0, max_value=50000.0, value=1000.0, step=100.0)
        run_bg = st.checkbox("Stream in background", value=False)

        c_btn1, c_btn2, c_btn3 = st.columns(3)
        if c_btn1.button("Start", type="primary", use_container_width=True):
            with st.spinner("Starting simulation..."):
                try:
                    resp = client.start_simulation(
                        {
                            "strategy_name": strategy_name,
                            "scenario": scenario,
                            "seed": int(seed),
                            "num_steps": int(num_steps),
                            "fee_rate_bps": str(fee_bps),
                            "base_half_spread": str(base_half_spread),
                            "quote_size": int(quote_size),
                            "risk_aversion": str(risk_aversion),
                            "volatility_multiplier": str(vol_mult),
                            "max_abs_inventory": int(max_inv),
                            "max_loss_limit": str(max_loss),
                            "step_delay_ms": 15.0 if run_bg else 0.0,
                            "run_in_background": run_bg,
                        }
                    )
                    st.session_state.selected_session_id = resp.get("session_id")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(str(exc))

        if c_btn2.button("Stop", use_container_width=True):
            try:
                client.stop_simulation()
                st.rerun()
            except ApiClientError as exc:
                st.error(str(exc))

        if c_btn3.button("Refresh", use_container_width=True):
            st.rerun()

        st.divider()
        st.subheader("Session History")
        try:
            sessions_resp = client.sessions(limit=30)
            sessions_list = sessions_resp.get("sessions", [])
        except ApiClientError as exc:
            sessions_list = []
            st.warning(str(exc))

        session_options = ["CURRENT / LATEST"] + [
            f"{s['session_id']} ({s['strategy_name']} | {s['scenario']} | {s['status']})"
            for s in sessions_list
        ]
        chosen_label = st.selectbox("Inspect Session", options=session_options, index=0)
        if chosen_label == "CURRENT / LATEST":
            active_view_session = None
        else:
            active_view_session = chosen_label.split(" ")[0]

        if st.button("Reset View to Latest", use_container_width=True):
            st.session_state.selected_session_id = None
            st.rerun()

    # Fetch live/selected state from FastAPI.
    try:
        sim_status = client.simulation_status()
        mkt_data = client.market_state(session_id=active_view_session)
        inv_data = client.inventory(session_id=active_view_session)
        risk_data = client.risk(session_id=active_view_session)
        analytics_data = client.analytics(session_id=active_view_session)
        orders_data = client.orders(session_id=active_view_session, limit=200)
        trades_data = client.trades(session_id=active_view_session, limit=500)
        ob_data = client.orderbook(levels=10)
        bench_data = client.benchmarks()
    except ApiClientError as exc:
        st.error(f"Failed loading telemetry from FastAPI: {exc}")
        st.stop()

    resolved_sid = mkt_data.get("session_id") or sim_status.get("session_id")
    is_historical = active_view_session is not None and active_view_session != sim_status.get("session_id")

    st.markdown(
        f"""
        <div class="status-banner">
            <strong>View Mode:</strong> {"HISTORICAL ARCHIVE" if is_historical else "CURRENT / LIVE SESSION"}
            &nbsp;|&nbsp; <strong>Session ID:</strong> <code>{resolved_sid or "None"}</code>
            &nbsp;|&nbsp; <strong>Lifecycle:</strong> <code>{sim_status.get("status", "IDLE")}</code>
            ({sim_status.get("steps_completed", 0)}/{sim_status.get("num_steps", 0)} steps)
        </div>
        """,
        unsafe_allow_html=True,
    )

    metrics = analytics_data.get("metrics") or {}
    latency = analytics_data.get("latency") or {}
    curr_inv = inv_data.get("current") or {}
    curr_risk = risk_data.get("current_decision") or {}

    if not mkt_data.get("has_data"):
        st.info(
            "No simulation session recorded yet. Configure parameters in the sidebar and click **Start** to run a simulation."
        )
    else:
        # Overview KPIs
        k1, k2, k3, k4, k5, k6 = st.columns(6)
        k1.metric("Total P&L", f"${_to_float(metrics.get('total_pnl', curr_inv.get('total_pnl')), 0.0):,.2f}")
        k2.metric("Net Equity", f"${_to_float(metrics.get('final_equity', curr_inv.get('equity')), 0.0):,.2f}")
        k3.metric("Inventory", f"{curr_inv.get('inventory', 0)}")
        sharpe_val = _to_float(metrics.get("sharpe_ratio_per_step"))
        k4.metric("Sharpe / Step", f"{sharpe_val:.4f}" if sharpe_val is not None else "N/A")
        k5.metric("Max Drawdown", f"{(_to_float(metrics.get('max_drawdown_pct'), 0.0) or 0.0) * 100:.2f}%")
        k6.metric(
            "Fill Rate (Exec Only)",
            f"{(_to_float(metrics.get('fill_rate'), 0.0) or 0.0) * 100:.1f}%",
        )
        if metrics.get("zero_fee_assumptions"):
            st.warning("Zero-fee assumption active (fee_rate_bps = 0). Real-world profitability cannot be inferred.")

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "Live Quotes, Order Book & Trades",
            "Equity, Inventory & Markout Analytics",
            "Risk Monitor & Kill Switch",
            "Multi-Scenario Benchmarks",
        ]
    )

    steps_df = _build_steps_dataframe(
        inv_data.get("history", []),
        risk_data.get("history", []),
        mkt_data.get("history", []),
    )
    trades_df = pd.DataFrame(trades_data.get("trades", []))
    orders_df = pd.DataFrame(orders_data.get("orders", []))

    with tab1:
        col_q1, col_q2 = st.columns(2)
        with col_q1:
            st.subheader("Adaptive vs. Baseline Quote Comparison")
            adaptive_q = mkt_data.get("adaptive_quote")
            baseline_q = mkt_data.get("baseline_quote")
            if adaptive_q and baseline_q:
                q_rows = [
                    {
                        "Strategy": "Adaptive (Inventory + Vol)",
                        "Mid": adaptive_q["mid_price"],
                        "Reservation": adaptive_q["reservation_price"],
                        "Skew": f"{float(adaptive_q['reservation_price']) - float(adaptive_q['mid_price']):+.4f}",
                        "Bid": adaptive_q["bid"]["price"],
                        "Ask": adaptive_q["ask"]["price"],
                        "Half-Spread": adaptive_q["half_spread"],
                    },
                    {
                        "Strategy": "Fixed Baseline",
                        "Mid": baseline_q["mid_price"],
                        "Reservation": baseline_q["reservation_price"],
                        "Skew": "0.0000",
                        "Bid": baseline_q["bid"]["price"],
                        "Ask": baseline_q["ask"]["price"],
                        "Half-Spread": baseline_q["half_spread"],
                    },
                ]
                st.dataframe(pd.DataFrame(q_rows), use_container_width=True, hide_index=True)
            elif not steps_df.empty:
                st.caption("Showing latest persisted step quote from archive.")
                st.dataframe(
                    steps_df[["step", "mark_price", "quoted_bid", "quoted_ask", "quoted_spread", "reservation_price"]].tail(5),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("No quotes recorded yet.")

        with col_q2:
            st.subheader("Limit Order Book Depth")
            if ob_data.get("has_data") and not is_historical:
                bids = ob_data.get("bids", [])
                asks = ob_data.get("asks", [])
                depth_rows = [
                    {"Side": "BID", "Price": float(b["price"]), "Quantity": b["total_quantity"], "Orders": b["order_count"]}
                    for b in bids
                ] + [
                    {"Side": "ASK", "Price": float(a["price"]), "Quantity": a["total_quantity"], "Orders": a["order_count"]}
                    for a in asks
                ]
                if depth_rows:
                    depth_df = pd.DataFrame(depth_rows)
                    fig_ob = px.bar(
                        depth_df,
                        x="Price",
                        y="Quantity",
                        color="Side",
                        color_discrete_map={"BID": "#00D4AA", "ASK": "#FF5B6E"},
                        title=f"Resting LOB Depth (Best Bid={ob_data.get('best_bid')} | Best Ask={ob_data.get('best_ask')})",
                    )
                    fig_ob.update_layout(**_DARK_LAYOUT, height=280)
                    st.plotly_chart(fig_ob, use_container_width=True)
                else:
                    st.caption("Order book has no resting levels at end of session.")
            else:
                st.caption("Live order book depth applies to the active in-memory session.")

        col_t1, col_t2 = st.columns(2)
        with col_t1:
            st.subheader("Recent Executions (Trades)")
            if not trades_df.empty:
                st.dataframe(trades_df.tail(25), use_container_width=True, hide_index=True)
            else:
                st.caption("No trades executed in this session.")
        with col_t2:
            st.subheader("Recent Orders")
            if not orders_df.empty:
                st.dataframe(orders_df.head(25), use_container_width=True, hide_index=True)
            else:
                st.caption("No orders recorded in this session.")

    with tab2:
        if steps_df.empty:
            st.info("Run or select a session to inspect equity, drawdown, inventory, and markouts.")
        else:
            c1, c2 = st.columns(2)
            with c1:
                fig_eq = go.Figure()
                fig_eq.add_trace(go.Scatter(x=steps_df["step"], y=steps_df["equity"], name="Net Equity", line=dict(color="#00D4AA")))
                fig_eq.update_layout(**_DARK_LAYOUT, title="Equity Curve", xaxis_title="Step", yaxis_title="Equity ($)")
                st.plotly_chart(fig_eq, use_container_width=True)

            with c2:
                fig_dd = px.area(steps_df, x="step", y="drawdown_pct", title="Drawdown (%)")
                fig_dd.update_traces(line_color="#FF5B6E")
                fig_dd.update_layout(**_DARK_LAYOUT, xaxis_title="Step", yaxis_title="Drawdown (%)")
                st.plotly_chart(fig_dd, use_container_width=True)

            c3, c4 = st.columns(2)
            with c3:
                fig_inv = px.line(steps_df, x="step", y="inventory", title="Signed Inventory Trajectory")
                fig_inv.update_traces(line_color="#60A5FA")
                fig_inv.update_layout(**_DARK_LAYOUT, xaxis_title="Step", yaxis_title="Inventory (Units)")
                st.plotly_chart(fig_inv, use_container_width=True)

            with c4:
                fig_sp = go.Figure()
                if "quoted_spread" in steps_df.columns:
                    fig_sp.add_trace(go.Scatter(x=steps_df["step"], y=steps_df["quoted_spread"], name="Quoted Spread", line=dict(color="#FBBF24")))
                if "toxicity_score" in steps_df.columns:
                    fig_sp.add_trace(go.Scatter(x=steps_df["step"], y=steps_df["toxicity_score"], name="Toxicity Score", yaxis="y2", line=dict(color="#F472B6")))
                fig_sp.update_layout(
                    **_DARK_LAYOUT,
                    title="Quoted Spread & Adverse Selection Toxicity",
                    xaxis_title="Step",
                    yaxis=dict(title="Spread ($)"),
                    yaxis2=dict(title="Toxicity [0-1]", overlaying="y", side="right", range=[0, 1]),
                )
                st.plotly_chart(fig_sp, use_container_width=True)

            st.subheader("Session Metrics & CSV Export")
            if metrics:
                st.json(
                    {
                        "total_pnl": metrics.get("total_pnl"),
                        "realized_pnl": metrics.get("realized_pnl"),
                        "unrealized_pnl": metrics.get("unrealized_pnl"),
                        "total_transaction_costs": metrics.get("total_transaction_costs"),
                        "win_rate": metrics.get("win_rate"),
                        "average_quoted_spread": metrics.get("average_quoted_spread"),
                        "average_execution_spread": metrics.get("average_execution_spread"),
                        "mean_markout": metrics.get("mean_markout"),
                        "adverse_markout_rate": metrics.get("adverse_markout_rate"),
                        "steps_per_second": latency.get("steps_per_second"),
                    }
                )
            exp_c1, exp_c2 = st.columns(2)
            exp_c1.download_button(
                "Export Steps CSV",
                data=steps_df.to_csv(index=False).encode("utf-8"),
                file_name=f"{resolved_sid or 'session'}_steps.csv",
                mime="text/csv",
            )
            if not trades_df.empty:
                exp_c2.download_button(
                    "Export Trades CSV",
                    data=trades_df.to_csv(index=False).encode("utf-8"),
                    file_name=f"{resolved_sid or 'session'}_trades.csv",
                    mime="text/csv",
                )

    with tab3:
        st.subheader("Real-Time Risk & Adverse Selection Monitor")
        if not curr_risk:
            st.info("No risk decisions recorded yet.")
        else:
            r1, r2, r3, r4 = st.columns(4)
            r1.metric("Primary Action", str(curr_risk.get("primary_action", "N/A")))
            r2.metric("Limit Status", str(curr_risk.get("limit_status", "N/A")))
            r3.metric("Kill Switch", "ACTIVE" if curr_risk.get("kill_switch_active") else "ARMED / OK")
            r4.metric("Toxicity Score", f"{_to_float(curr_risk.get('toxicity_score'), 0.0):.3f}")

            as_snap = risk_data.get("adverse_selection")
            if as_snap:
                st.json(as_snap)

            if not steps_df.empty and "primary_action" in steps_df.columns:
                action_counts = steps_df["primary_action"].value_counts().reset_index()
                action_counts.columns = ["Risk Action", "Steps"]
                fig_act = px.bar(action_counts, x="Risk Action", y="Steps", title="Risk Action Distribution")
                fig_act.update_layout(**_DARK_LAYOUT, height=280)
                st.plotly_chart(fig_act, use_container_width=True)

    with tab4:
        st.subheader("Baseline vs. Adaptive Multi-Scenario Benchmarks")
        if st.button("Run Fresh Benchmark Suite (Fast 150-Step Sweep)"):
            with st.spinner("Running controlled multi-seed benchmark..."):
                try:
                    bench_data = client.run_benchmarks(
                        {"num_steps": 150, "fee_rate_bps": "1.0", "dev_seeds": [11, 22, 33], "eval_seeds": [101, 202, 303]}
                    )
                    st.success("Benchmark completed and persisted to SQLite.")
                except ApiClientError as exc:
                    st.error(str(exc))

        if not bench_data.get("available"):
            st.info("No benchmark results available yet. Run `scripts/run_benchmark.py` or click the button above.")
        else:
            aggs = pd.DataFrame(bench_data.get("aggregates", []))
            paired = pd.DataFrame(bench_data.get("paired_comparisons", []))
            split_choice = st.radio("Seed Split", options=["evaluation_oos", "development"], horizontal=True)

            if not aggs.empty:
                sub_agg = aggs[aggs["split"] == split_choice]
                fig_b = px.bar(
                    sub_agg,
                    x="scenario",
                    y="mean_pnl",
                    color="strategy_name",
                    barmode="group",
                    title=f"Mean P&L by Scenario ({split_choice})",
                )
                fig_b.update_layout(**_DARK_LAYOUT, height=340)
                st.plotly_chart(fig_b, use_container_width=True)
                st.dataframe(sub_agg, use_container_width=True, hide_index=True)

            if not paired.empty:
                st.subheader("Paired Statistical Comparisons (Adaptive - Fixed Baseline, 95% Student-t CI)")
                st.dataframe(paired[paired["split"] == split_choice], use_container_width=True, hide_index=True)


if __name__ == "__main__":
    render_dashboard()

