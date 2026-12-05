import { useState } from "react";
import Plot from "react-plotly.js";
import { BookOpen, Layers, Repeat } from "lucide-react";
import { useSimulation } from "../context/SimulationContext";
import { PanelSkeleton } from "../components/Skeleton";

export default function OrderBookPage() {
  const { orderbook, marketState, orders, trades, isHistorical, loading } = useSimulation();
  const [ownerFilter, setOwnerFilter] = useState("ALL");

  if (loading && !orderbook && orders.length === 0) {
    return <PanelSkeleton />;
  }

  const bids = orderbook?.bids || [];
  const asks = orderbook?.asks || [];
  const adaptiveQ = marketState?.adaptive_quote || null;
  const baselineQ = marketState?.baseline_quote || null;

  const ownerOptions = Array.from(new Set(orders.map((o) => o.owner_id).filter(Boolean)));
  const filteredOrders =
    ownerFilter === "ALL"
      ? orders
      : orders.filter((o) => o.owner_id === ownerFilter);

  return (
    <>
      <section className="dashboard-grid-primary">
        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">
              <BookOpen size={17} className="text-cyan" />
              <span>Limit Order Book Depth</span>
            </h2>
            {orderbook?.has_data && !isHistorical ? (
              <span className="badge badge--cyan mono">
                Bid: {orderbook.best_bid ?? "—"} | Ask: {orderbook.best_ask ?? "—"} | Spread:{" "}
                {orderbook.spread ?? "—"}
              </span>
            ) : (
              <span className="badge badge--warn">
                {isHistorical ? "Archive View (No Live LOB)" : "Book Empty"}
              </span>
            )}
          </div>

          {orderbook?.has_data && !isHistorical && (bids.length > 0 || asks.length > 0) ? (
            <Plot
              data={[
                {
                  x: bids.map((b) => Number(b.price)),
                  y: bids.map((b) => b.total_quantity),
                  type: "bar",
                  name: "Resting Bids",
                  marker: { color: "#10b981" },
                },
                {
                  x: asks.map((a) => Number(a.price)),
                  y: asks.map((a) => a.total_quantity),
                  type: "bar",
                  name: "Resting Asks",
                  marker: { color: "#ef4444" },
                },
              ]}
              layout={{
                autosize: true,
                height: 300,
                barmode: "group",
                paper_bgcolor: "rgba(0,0,0,0)",
                plot_bgcolor: "rgba(11, 18, 34, 0.55)",
                font: { color: "#94a3b8", size: 12 },
                margin: { l: 55, r: 20, t: 20, b: 40 },
                xaxis: { title: "Price ($)", gridcolor: "rgba(148, 163, 184, 0.1)" },
                yaxis: { title: "Total Quantity", gridcolor: "rgba(148, 163, 184, 0.1)" },
              }}
              config={{ responsive: true, displayModeBar: false }}
              style={{ width: "100%" }}
            />
          ) : (
            <p className="text-muted" style={{ margin: 0 }}>
              {isHistorical
                ? "Live LOB depth applies only to the active in-memory session; inspect orders and trades below."
                : "No resting limit levels currently in the order book. Start a simulation from Overview."}
            </p>
          )}
        </article>

        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">
              <Repeat size={17} className="text-violet" />
              <span>Quote Snapshot Comparison</span>
            </h2>
            <span className="badge badge--violet">Strategy State</span>
          </div>
          {adaptiveQ && baselineQ ? (
            <div className="terminal-table-wrap">
              <table className="terminal-table">
                <thead>
                  <tr>
                    <th>Strategy</th>
                    <th>Mid</th>
                    <th>Reserv.</th>
                    <th>Skew</th>
                    <th>Bid</th>
                    <th>Ask</th>
                  </tr>
                </thead>
                <tbody className="mono">
                  <tr>
                    <td style={{ fontFamily: "var(--font-sans)" }}>Adaptive</td>
                    <td>{adaptiveQ.mid_price}</td>
                    <td className="text-violet">{adaptiveQ.reservation_price}</td>
                    <td>
                      {(Number(adaptiveQ.reservation_price) - Number(adaptiveQ.mid_price)).toFixed(4)}
                    </td>
                    <td className="text-positive">{adaptiveQ.bid.price}</td>
                    <td className="text-negative">{adaptiveQ.ask.price}</td>
                  </tr>
                  <tr>
                    <td style={{ fontFamily: "var(--font-sans)" }}>Fixed Baseline</td>
                    <td>{baselineQ.mid_price}</td>
                    <td>{baselineQ.reservation_price}</td>
                    <td>
                      {(Number(baselineQ.reservation_price) - Number(baselineQ.mid_price)).toFixed(4)}
                    </td>
                    <td className="text-positive">{baselineQ.bid.price}</td>
                    <td className="text-negative">{baselineQ.ask.price}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-muted" style={{ margin: 0 }}>
              No active quote pair snapshot available.
            </p>
          )}
        </article>
      </section>

      <section className="dashboard-grid-secondary">
        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">
              <Layers size={17} className="text-cyan" />
              <span>Order Lifecycle Log ({filteredOrders.length})</span>
            </h2>
            <select
              className="select-control"
              value={ownerFilter}
              onChange={(e) => setOwnerFilter(e.target.value)}
            >
              <option value="ALL">All Owners</option>
              {ownerOptions.map((owner) => (
                <option key={owner} value={owner}>
                  {owner}
                </option>
              ))}
            </select>
          </div>
          {filteredOrders.length === 0 ? (
            <p className="text-muted">No orders recorded.</p>
          ) : (
            <div className="terminal-table-wrap">
              <table className="terminal-table">
                <thead>
                  <tr>
                    <th>Order ID</th>
                    <th>Owner</th>
                    <th>Side</th>
                    <th>Type</th>
                    <th>Price</th>
                    <th>Filled / Orig</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody className="mono">
                  {filteredOrders.slice(0, 60).map((o) => (
                    <tr key={o.order_id}>
                      <td>{o.order_id}</td>
                      <td>{o.owner_id}</td>
                      <td className={o.side === "BUY" ? "text-positive" : "text-negative"}>
                        {o.side}
                      </td>
                      <td>{o.order_type}</td>
                      <td>{o.price ?? "MKT"}</td>
                      <td>
                        {o.filled_quantity}/{o.original_quantity}
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            o.status === "FILLED"
                              ? "badge--positive"
                              : o.status === "CANCELLED"
                              ? "badge--negative"
                              : o.status === "PARTIALLY_FILLED"
                              ? "badge--warn"
                              : "badge--cyan"
                          }`}
                        >
                          {o.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </article>

        <article className="glass-card">
          <div className="panel-header">
            <h2 className="panel-title">
              <Layers size={17} className="text-violet" />
              <span>Executed Trades ({trades.length})</span>
            </h2>
          </div>
          {trades.length === 0 ? (
            <p className="text-muted">No trades recorded.</p>
          ) : (
            <div className="terminal-table-wrap">
              <table className="terminal-table">
                <thead>
                  <tr>
                    <th>Trade ID</th>
                    <th>Step</th>
                    <th>Side</th>
                    <th>Qty</th>
                    <th>Price</th>
                    <th>Spread</th>
                    <th>Fee</th>
                  </tr>
                </thead>
                <tbody className="mono">
                  {trades.slice(-60).reverse().map((t) => (
                    <tr key={t.trade_id}>
                      <td>{t.trade_id}</td>
                      <td>{t.step}</td>
                      <td className={t.side === "BUY" ? "text-positive" : "text-negative"}>
                        {t.side}
                      </td>
                      <td>{t.execution_quantity}</td>
                      <td>{t.execution_price}</td>
                      <td>{t.execution_spread}</td>
                      <td>{t.fee_paid}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </article>
      </section>
    </>
  );
}

