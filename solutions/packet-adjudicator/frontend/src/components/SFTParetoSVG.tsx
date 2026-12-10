import type { ParetoPoint } from "../types";

interface Props {
  points: ParetoPoint[];
}

/** Strict-CSP SVG Scatter/Pareto Curve: Accuracy (%) vs. Cost per 1,000 Packets (USD). */
export function SFTParetoSVG({ points }: Props) {
  if (!points.length) return null;
  const W = 640;
  const H = 280;
  const padL = 62;
  const padR = 44;
  const padT = 30;
  const padB = 46;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const maxCost = Math.max(120, ...points.map((p) => p.cost_per_1k_docs_usd));
  const minAcc = 78;
  const maxAcc = 100;

  const xFor = (cost: number) => padL + (cost / maxCost) * plotW;
  const yFor = (acc: number) => padT + ((maxAcc - acc) / (maxAcc - minAcc)) * plotH;

  const sorted = [...points].sort((a, b) => a.cost_per_1k_docs_usd - b.cost_per_1k_docs_usd);
  const polyPoints = sorted.map((p) => `${xFor(p.cost_per_1k_docs_usd).toFixed(1)},${yFor(p.accuracy_pct).toFixed(1)}`).join(" ");

  const dotClass = (tier: string) => {
    if (tier === "sft_distilled") return "dot-sft";
    if (tier === "flagship") return "dot-flagship";
    if (tier === "frontier") return "dot-frontier";
    return "dot-baseline";
  };

  const labelPos = (pt: ParetoPoint): { anchor: "start" | "end"; dx: number; dy: number } => {
    if (pt.id === "claude_opus_5_5") return { anchor: "end", dx: -10, dy: -12 };
    if (pt.id === "gemini_4_carbon") return { anchor: "end", dx: -10, dy: 20 };
    if (pt.id === "sft_tuned_flash") return { anchor: "start", dx: 12, dy: 18 };
    if (pt.id === "gemini_4_hydrogen") return { anchor: "start", dx: 10, dy: -11 };
    return { anchor: "start", dx: 12, dy: 4 };
  };

  return (
    <svg className="chart-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="SFT Accuracy vs Cost per 1,000 Docs Pareto Curve">
      {[80, 85, 90, 95, 100].map((acc) => {
        const y = yFor(acc);
        return (
          <g key={acc}>
            <line x1={padL} y1={y} x2={W - padR} y2={y} className="chart-grid" />
            <text x={padL - 10} y={y + 4} textAnchor="end" className="chart-text">
              {acc}%
            </text>
          </g>
        );
      })}
      {[0, 30, 60, 90, 120].map((cost) => {
        const x = xFor(cost);
        return (
          <g key={cost}>
            <line x1={x} y1={padT} x2={x} y2={H - padB} className="chart-grid" />
            <text x={x} y={H - padB + 18} textAnchor="middle" className="chart-text">
              ${cost}
            </text>
          </g>
        );
      })}
      <line x1={padL} y1={H - padB} x2={W - padR} y2={H - padB} className="chart-axis" />
      <line x1={padL} y1={padT} x2={padL} y2={H - padB} className="chart-axis" />

      <polyline points={polyPoints} className="pareto-line" />

      {points.map((pt) => {
        const cx = xFor(pt.cost_per_1k_docs_usd);
        const cy = yFor(pt.accuracy_pct);
        const { anchor, dx, dy } = labelPos(pt);
        return (
          <g key={pt.id}>
            <circle cx={cx} cy={cy} r={pt.tier === "sft_distilled" ? 8 : 6.5} className={dotClass(pt.tier)} />
            <text x={cx + dx} y={cy + dy} textAnchor={anchor} className="chart-value">
              {pt.label.split("(")[0].trim()} ({pt.accuracy_pct}% · ${pt.cost_per_1k_docs_usd})
            </text>
          </g>
        );
      })}

      <text x={W / 2} y={H - 8} textAnchor="middle" className="chart-text">
        Inference Cost per 1,000 Multimodal Packets (USD)
      </text>
    </svg>
  );
}
