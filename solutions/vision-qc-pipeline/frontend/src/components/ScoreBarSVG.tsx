interface Props {
  score: number;
  variant: "adk" | "baseline";
  label: string;
}

/** Strict-CSP SVG metric bar (0.0 to 1.0) using geometry attributes instead of inline styles. */
export function ScoreBarSVG({ score, variant, label }: Props) {
  const clamped = Math.max(0, Math.min(1, score));
  const fillClass =
    clamped < 0.45 ? "score-bar-low" : variant === "adk" ? "score-bar-adk" : "score-bar-baseline";
  const barW = clamped <= 0 ? 0 : Math.max(4, Math.round(clamped * 400));
  return (
    <svg
      className="score-bar-svg"
      viewBox="0 0 400 10"
      preserveAspectRatio="none"
      role="img"
      aria-label={`${label}: ${(clamped * 100).toFixed(0)}%`}
    >
      <rect x={0} y={0} width={400} height={10} rx={3} className="score-bar-track" />
      {barW > 0 && <rect x={0} y={0} width={barW} height={10} rx={3} className={fillClass} />}
    </svg>
  );
}
