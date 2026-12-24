import type { ParetoItem } from "../types";

interface Props {
  items: ParetoItem[];
}

/** Strict-CSP pure-SVG Defect Pareto Chart (bars by defect count + cumulative % polyline). */
export function DefectParetoSVG({ items }: Props) {
  const W = 540;
  const H = 260;
  const padL = 44;
  const padR = 44;
  const padT = 24;
  const padB = 52;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  if (items.length === 0) {
    return (
      <svg className="chart-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Empty Pareto chart">
        <text x={W / 2} y={H / 2} textAnchor="middle" className="chart-axis">
          No defect counts to plot.
        </text>
      </svg>
    );
  }

  const maxCount = Math.max(1, ...items.map((i) => i.count)) * 1.15;
  const slotW = plotW / items.length;
  const barW = Math.min(64, slotW * 0.62);

  const cumPts = items
    .map((item, idx) => {
      const cx = padL + idx * slotW + slotW / 2;
      const cy = padT + plotH - (item.cumulative_pct / 100) * plotH;
      return `${cx.toFixed(1)},${cy.toFixed(1)}`;
    })
    .join(" ");

  return (
    <svg
      className="chart-svg"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label="Defect Pareto frequency bars and cumulative percentage line"
    >
      {[0, 0.25, 0.5, 0.75, 1.0].map((f, idx) => {
        const y = padT + plotH - f * plotH;
        return (
          <g key={idx}>
            <line x1={padL} y1={y} x2={W - padR} y2={y} className="chart-grid" />
            <text x={padL - 6} y={y + 3.5} textAnchor="end" className="chart-axis">
              {Math.round(maxCount * f)}
            </text>
            <text x={W - padR + 6} y={y + 3.5} textAnchor="start" className="chart-axis">
              {Math.round(f * 100)}%
            </text>
          </g>
        );
      })}

      {items.map((item, idx) => {
        const cx = padL + idx * slotW + slotW / 2;
        const bh = Math.max(4, (item.count / maxCount) * plotH);
        const y = padT + plotH - bh;
        const cls = item.severity === "CRITICAL" ? "pareto-bar-critical" : "pareto-bar-minor";
        const shortLabel =
          item.defect_code.length > 20 ? `${item.defect_code.slice(0, 19)}…` : item.defect_code;
        return (
          <g key={item.defect_code}>
            <title>
              {item.defect_code}: {item.count} ({item.share_pct}%, cum {item.cumulative_pct}%)
            </title>
            <rect x={cx - barW / 2} y={y} width={barW} height={bh} rx={4} className={cls} />
            <text x={cx} y={y - 5} textAnchor="middle" className="chart-axis">
              {item.count}
            </text>
            <text x={cx} y={H - 28} textAnchor="middle" className="chart-axis">
              {shortLabel}
            </text>
            <text x={cx} y={H - 14} textAnchor="middle" className="chart-axis">
              {item.share_pct.toFixed(1)}%
            </text>
          </g>
        );
      })}

      <polyline points={cumPts} className="pareto-cum-line" />
      {items.map((item, idx) => {
        const cx = padL + idx * slotW + slotW / 2;
        const cy = padT + plotH - (item.cumulative_pct / 100) * plotH;
        return <circle key={`cd-${item.defect_code}`} cx={cx} cy={cy} r={3.8} className="pareto-cum-dot" />;
      })}
    </svg>
  );
}
