interface Props {
  manualCostPerCase: number;
  blendedCostPerCase: number;
  aiApiOnlyPerCase: number;
}

/** Strict-CSP SVG Horizontal Bar Comparison: Manual Adjudication vs. AI + Exception Review. */
export function ROICostBarSVG({ manualCostPerCase, blendedCostPerCase, aiApiOnlyPerCase }: Props) {
  const W = 560;
  const H = 156;
  const labelW = 175;
  const maxVal = Math.max(manualCostPerCase, 1);
  const barMaxW = W - labelW - 95;

  const rows = [
    { label: "Manual Review Baseline", val: manualCostPerCase, cls: "bar-manual" },
    { label: "AI + 6m Exception Blended", val: blendedCostPerCase, cls: "bar-ai" },
    { label: "Pure Google Cloud AI API", val: aiApiOnlyPerCase, cls: "bar-ai" },
  ];

  return (
    <svg className="chart-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Unit cost per packet comparison">
      {rows.map((r, idx) => {
        const y = 18 + idx * 44;
        const bw = Math.max(6, (r.val / maxVal) * barMaxW);
        return (
          <g key={r.label}>
            <text x={labelW - 10} y={y + 18} textAnchor="end" className="chart-text">
              {r.label}
            </text>
            <rect x={labelW} y={y} width={bw} height={26} rx={6} className={r.cls} />
            <text x={labelW + bw + 8} y={y + 18} className="chart-value">
              ${r.val.toFixed(r.val < 1 ? 4 : 2)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
