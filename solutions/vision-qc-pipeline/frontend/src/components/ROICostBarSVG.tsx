interface Props {
  monthlySavingsUsd: number;
  tier1MonthlyUsd: number;
  tier2MonthlyUsd: number;
}

/** Strict-CSP SVG Horizontal Bar Comparison: Monthly QC Savings vs. Tier-1 & Tier-2 GCP Spend. */
export function ROICostBarSVG({ monthlySavingsUsd, tier1MonthlyUsd, tier2MonthlyUsd }: Props) {
  const W = 680;
  const H = 152;
  const labelW = 225;
  const maxVal = Math.max(monthlySavingsUsd, tier2MonthlyUsd, tier1MonthlyUsd, 1);
  const barMaxW = W - labelW - 145;

  const rows = [
    { label: "Monthly Scrap & Labor Savings", val: monthlySavingsUsd, cls: "bar-savings" },
    { label: "Tier-1 Serverless GCP", val: tier1MonthlyUsd, cls: "bar-tier1" },
    { label: "Tier-2 Dataflow Flex GCP", val: tier2MonthlyUsd, cls: "bar-tier2" },
  ];

  return (
    <svg
      className="chart-svg-roi"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label="Monthly visual QC scrap and labor savings versus Google Cloud TCO comparison"
    >
      {rows.map((r, idx) => {
        const y = 18 + idx * 42;
        const bw = Math.max(8, (r.val / maxVal) * barMaxW);
        return (
          <g key={r.label}>
            <text x={labelW - 12} y={y + 18} textAnchor="end" className="chart-text">
              {r.label}
            </text>
            <rect x={labelW} y={y} width={bw} height={26} rx={6} className={r.cls} />
            <text x={labelW + bw + 8} y={y + 18} className="chart-value">
              ${r.val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}/mo
            </text>
          </g>
        );
      })}
    </svg>
  );
}
