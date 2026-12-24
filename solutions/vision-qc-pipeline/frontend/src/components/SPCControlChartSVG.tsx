import type { SPCPoint } from "../types";

interface Props {
  series: SPCPoint[];
}

/** Strict-CSP pure-SVG SPC Control Chart with shaded lower/upper confidence band & anomaly callouts. */
export function SPCControlChartSVG({ series }: Props) {
  const W = 760;
  const H = 260;
  const padL = 52;
  const padR = 26;
  const padT = 22;
  const padB = 36;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  if (series.length === 0) {
    return (
      <svg className="chart-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Empty SPC chart">
        <text x={W / 2} y={H / 2} textAnchor="middle" className="chart-axis">
          No shift telemetry available.
        </text>
      </svg>
    );
  }

  const maxY = Math.max(
    0.06,
    ...series.map((p) => Math.max(p.defect_rate, p.upper_bound))
  ) * 1.15;

  const xAt = (idx: number) =>
    series.length === 1 ? padL + plotW / 2 : padL + (idx / (series.length - 1)) * plotW;
  const yAt = (val: number) => padT + plotH - (Math.max(0, val) / maxY) * plotH;

  const upperPts = series.map((p, i) => `${xAt(i).toFixed(1)},${yAt(p.upper_bound).toFixed(1)}`);
  const lowerPts = [...series]
    .reverse()
    .map((p, ri) => `${xAt(series.length - 1 - ri).toFixed(1)},${yAt(p.lower_bound).toFixed(1)}`);
  const bandPolygon = [...upperPts, ...lowerPts].join(" ");
  const uclLine = upperPts.join(" ");
  const rateLine = series.map((p, i) => `${xAt(i).toFixed(1)},${yAt(p.defect_rate).toFixed(1)}`).join(" ");

  const yTicks = [0, 0.25, 0.5, 0.75, 1.0].map((f) => maxY * f);
  const xStep = Math.max(1, Math.floor(series.length / 6));

  return (
    <svg
      className="chart-svg"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label="Statistical process control defect rate chart with confidence bounds and anomaly points"
    >
      {yTicks.map((val, idx) => {
        const y = yAt(val);
        return (
          <g key={idx}>
            <line x1={padL} y1={y} x2={W - padR} y2={y} className="chart-grid" />
            <text x={padL - 8} y={y + 3.5} textAnchor="end" className="chart-axis">
              {(val * 100).toFixed(1)}%
            </text>
          </g>
        );
      })}

      <polygon points={bandPolygon} className="spc-band" />
      <polyline points={uclLine} className="spc-ucl-line" />
      <polyline points={rateLine} className="spc-rate-line" />

      {series.map((p, i) => {
        const cx = xAt(i);
        const cy = yAt(p.defect_rate);
        if (p.is_anomaly) {
          return (
            <g key={p.shift_ts}>
              <title>
                ANOMALY {p.shift_label}: {(p.defect_rate * 100).toFixed(2)}% (UCL{" "}
                {(p.upper_bound * 100).toFixed(2)}%, prob {(p.anomaly_probability * 100).toFixed(1)}%)
              </title>
              <circle cx={cx} cy={cy} r={8.5} className="spc-anomaly-ring" />
              <circle cx={cx} cy={cy} r={4.5} className="spc-dot-anomaly" />
            </g>
          );
        }
        return (
          <circle key={p.shift_ts} cx={cx} cy={cy} r={2.2} className="spc-dot-normal">
            <title>
              {p.shift_label}: {(p.defect_rate * 100).toFixed(2)}% ({p.defect_count}/{p.inspected_count})
            </title>
          </circle>
        );
      })}

      {series.map((p, i) => {
        if (i % xStep !== 0 && i !== series.length - 1) return null;
        return (
          <text key={`xl-${p.shift_ts}`} x={xAt(i)} y={H - 12} textAnchor="middle" className="chart-axis">
            {p.shift_label}
          </text>
        );
      })}
    </svg>
  );
}
