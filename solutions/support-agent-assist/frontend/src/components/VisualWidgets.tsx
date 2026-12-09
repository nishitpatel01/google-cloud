import React from "react";

const CITE_SPLIT_RE = /(\[KB:[A-Za-z0-9_.:-]+\])/g;

/** Render text safely with inline [KB:<id>] citation badges (zero innerHTML). */
export const CitedText: React.FC<{ text: string }> = ({ text }) => {
  const parts = (text || "").split(CITE_SPLIT_RE);
  return (
    <>
      {parts.map((part, idx) =>
        part.startsWith("[KB:") && part.endsWith("]") ? (
          <span key={idx} className="kb-cite-chip">
            {part}
          </span>
        ) : (
          <React.Fragment key={idx}>{part}</React.Fragment>
        )
      )}
    </>
  );
};

/** Pure SVG frustration & churn risk bar gauge (zero inline CSS). */
export const FrustrationGaugeSVG: React.FC<{
  score: number;
  sentiment: string;
  churnRisk: string;
}> = ({ score, sentiment, churnRisk }) => {
  const clamped = Math.max(0, Math.min(1, score));
  const fillWidth = Math.round(clamped * 280);
  const fillColor = clamped >= 0.7 ? "#c2593f" : clamped >= 0.4 ? "#b57a21" : "#2b6e5c";
  return (
    <svg
      viewBox="0 0 320 56"
      className="svg-chart"
      role="img"
      aria-label={`Frustration ${Math.round(clamped * 100)} percent, churn risk ${churnRisk}`}
    >
      <text x="0" y="14" fontSize="11" fontWeight="700" fill="#5c534c">
        SENTIMENT: {sentiment} · CHURN RISK: {churnRisk}
      </text>
      <text x="318" y="14" fontSize="12" fontWeight="700" textAnchor="end" fill={fillColor}>
        {Math.round(clamped * 100)}%
      </text>
      <rect x="0" y="24" width="280" height="12" rx="6" fill="#efe7da" />
      <rect x="0" y="24" width={Math.max(8, fillWidth)} height="12" rx="6" fill={fillColor} />
      <line x1="196" y1="20" x2="196" y2="40" stroke="#827870" strokeWidth="1.5" strokeDasharray="3,2" />
      <text x="196" y="51" fontSize="9.5" textAnchor="middle" fill="#827870">
        Handoff Gate (70%)
      </text>
    </svg>
  );
};

/** Pure SVG multi-axis competency radar chart for the Adaptive SOP Mastery Coach. */
export const CompetencyRadarSVG: React.FC<{
  topics: string[];
  learnerScores: Record<string, number>;
  teamAverages: Record<string, number>;
  learnerName: string;
}> = ({ topics, learnerScores, teamAverages, learnerName }) => {
  const list = topics.length >= 3 ? topics : [...topics, "governance", "escalation"].slice(0, 3);
  const cx = 190;
  const cy = 126;
  const radius = 72;
  const n = list.length;

  const pt = (idx: number, val: number): [number, number] => {
    const angle = (Math.PI * 2 * idx) / n - Math.PI / 2;
    const r = radius * Math.max(0.08, Math.min(1, val));
    return [cx + r * Math.cos(angle), cy + r * Math.sin(angle)];
  };

  const poly = (scores: Record<string, number>): string =>
    list
      .map((t, i) => {
        const [x, y] = pt(i, scores[t] ?? 0.5);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  return (
    <svg
      viewBox="0 0 380 264"
      className="svg-chart svg-radar"
      role="img"
      aria-label={`Competency radar chart for ${learnerName}`}
    >
      {[0.25, 0.5, 0.75, 0.8, 1.0].map((lvl) => (
        <polygon
          key={lvl}
          points={list
            .map((_, i) => {
              const [x, y] = pt(i, lvl);
              return `${x.toFixed(1)},${y.toFixed(1)}`;
            })
            .join(" ")}
          fill="none"
          stroke={lvl === 0.8 ? "#2b6e5c" : "#e4d9c9"}
          strokeWidth={lvl === 0.8 ? "1.4" : "1"}
          strokeDasharray={lvl === 0.8 ? "4,3" : undefined}
        />
      ))}
      {list.map((topic, i) => {
        const [ex, ey] = pt(i, 1.0);
        const [lx, ly] = pt(i, 1.32);
        return (
          <g key={topic}>
            <line x1={cx} y1={cy} x2={ex} y2={ey} stroke="#e4d9c9" strokeWidth="1" />
            <text
              x={lx}
              y={ly}
              fontSize="10.5"
              fontWeight="600"
              fill="#5c534c"
              textAnchor="middle"
            >
              {topic.replace(/_/g, " ").slice(0, 24)}
            </text>
          </g>
        );
      })}
      <polygon
        points={poly(teamAverages)}
        fill="rgba(52, 92, 133, 0.14)"
        stroke="#345c85"
        strokeWidth="1.6"
      />
      <polygon
        points={poly(learnerScores)}
        fill="rgba(194, 89, 63, 0.24)"
        stroke="#c2593f"
        strokeWidth="2.2"
      />
      <rect x="34" y="242" width="10" height="10" rx="2" fill="#c2593f" />
      <text x="49" y="251" fontSize="10.5" fill="#231f1d" fontWeight="600">
        {learnerName}
      </text>
      <rect x="190" y="242" width="10" height="10" rx="2" fill="#345c85" />
      <text x="205" y="251" fontSize="10.5" fill="#5c534c">
        Team Avg · Dashed = 80% Cert
      </text>
    </svg>
  );
};

/** Pure SVG horizontal cost comparison bars for Tier-1 vs. Tier-2 vs. Gross Savings. */
export const CostComparisonBarSVG: React.FC<{
  tier1Usd: number;
  tier2Usd: number;
  savingsUsd: number;
}> = ({ tier1Usd, tier2Usd, savingsUsd }) => {
  const maxVal = Math.max(tier1Usd, tier2Usd, savingsUsd, 100);
  const scale = (v: number) => Math.max(14, Math.round((v / maxVal) * 560));

  const rows = [
    { label: "Tier-1 Serverless Cost / mo", val: tier1Usd, color: "#2b6e5c" },
    { label: "Tier-2 Enterprise Cost / mo", val: tier2Usd, color: "#b57a21" },
    { label: "Monthly Support Savings", val: savingsUsd, color: "#c2593f" },
  ];

  return (
    <svg
      viewBox="0 0 920 118"
      className="svg-chart svg-bar"
      role="img"
      aria-label="Monthly TCO vs Savings chart"
    >
      {rows.map((r, idx) => {
        const y = 12 + idx * 34;
        return (
          <g key={r.label}>
            <text x="0" y={y + 13} fontSize="13" fontWeight="600" fill="#231f1d">
              {r.label}
            </text>
            <rect x="215" y={y} width="560" height="18" rx="5" fill="#efe7da" />
            <rect x="215" y={y} width={scale(r.val)} height="18" rx="5" fill={r.color} />
            <text x="910" y={y + 13} fontSize="13" fontWeight="700" textAnchor="end" fill="#231f1d">
              ${r.val.toLocaleString("en-US", { maximumFractionDigits: 0 })}
            </text>
          </g>
        );
      })}
    </svg>
  );
};
