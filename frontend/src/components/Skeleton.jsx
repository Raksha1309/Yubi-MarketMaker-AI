export function SkeletonBlock({ height = 16, width = "100%", className = "" }) {
  return (
    <div
      className={`skeleton-pulse ${className}`.trim()}
      style={{ height: typeof height === "number" ? `${height}px` : height, width }}
      aria-hidden="true"
    />
  );
}

export function KpiSkeletonGrid({ count = 6 }) {
  return (
    <section className="kpi-grid" aria-label="Loading performance KPIs" aria-busy="true">
      {Array.from({ length: count }).map((_, idx) => (
        <article className="glass-card" key={idx}>
          <div className="kpi-card-header">
            <SkeletonBlock height={12} width="55%" />
          </div>
          <SkeletonBlock height={26} width="72%" />
          <div className="kpi-meta" style={{ marginTop: "10px" }}>
            <SkeletonBlock height={11} width="48%" />
            <SkeletonBlock height={16} width="24%" />
          </div>
        </article>
      ))}
    </section>
  );
}

export function PanelSkeleton({ rows = 4, height = 180 }) {
  return (
    <section className="glass-card" aria-label="Loading panel" aria-busy="true">
      <div className="panel-header">
        <SkeletonBlock height={18} width="32%" />
        <SkeletonBlock height={20} width="14%" />
      </div>
      <SkeletonBlock height={height} width="100%" />
      {rows > 0 ? (
        <div style={{ display: "grid", gap: "10px", marginTop: "14px" }}>
          {Array.from({ length: rows }).map((_, idx) => (
            <SkeletonBlock key={idx} height={14} width={`${92 - idx * 8}%`} />
          ))}
        </div>
      ) : null}
    </section>
  );
}

