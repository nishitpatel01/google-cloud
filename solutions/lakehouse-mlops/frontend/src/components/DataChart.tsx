import type {
  ChartSpec,
  DriftFeatureScore,
  ShapleyFeatureAttribution,
} from "../types/lakehouse";
import { formatCompactNumber } from "../utils/format";

interface DataChartProps {
  spec: ChartSpec | null;
  rows: Record<string, unknown>[];
}

function toNum(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string") {
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function shortLabel(raw: unknown, maxLen = 15): string {
  const s = String(raw ?? "").replace(/T00:00:00.*$/, "");
  return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s;
}

export function DataChart({ spec, rows }: DataChartProps) {
  if (!spec || rows.length === 0 || spec.y_keys.length === 0) {
    return null;
  }

  const width = 760;
  const height = 270;
  const padL = 62;
  const padR = 24;
  const padT = 26;
  const padB = 58;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  if (spec.chart_type === "line_forecast") {
    const slice = rows.slice(-28);
    const yKey = spec.y_keys[0];
    const loKey = spec.lower_bound_key || "prediction_interval_lower_bound";
    const hiKey = spec.upper_bound_key || "prediction_interval_upper_bound";
    const typeKey = spec.series_type_key || "time_series_type";

    const pts = slice.map((r, idx) => ({
      idx,
      label: shortLabel(r[spec.x_key], 10),
      y: toNum(r[yKey]) ?? 0,
      lo: toNum(r[loKey]),
      hi: toNum(r[hiKey]),
      isForecast: String(r[typeKey] ?? "").toLowerCase() === "forecast",
    }));

    const allNums = pts.flatMap((p) => [p.y, ...(p.lo !== null ? [p.lo] : []), ...(p.hi !== null ? [p.hi] : [])]);
    const minV = Math.min(...allNums, 0);
    const maxV = Math.max(...allNums, 1);
    const span = Math.max(1e-6, maxV - minV);
    const xAt = (i: number) => padL + (pts.length > 1 ? (i / (pts.length - 1)) * plotW : plotW / 2);
    const yAt = (v: number) => padT + plotH - ((v - minV) / span) * plotH;

    const historyPts = pts.filter((p) => !p.isForecast);
    const forecastPts = pts.filter((p) => p.isForecast);
    const bridgePts =
      historyPts.length > 0 && forecastPts.length > 0
        ? [historyPts[historyPts.length - 1], ...forecastPts]
        : forecastPts;

    const histPath = historyPts.map((p, i) => `${i === 0 ? "M" : "L"} ${xAt(p.idx).toFixed(1)} ${yAt(p.y).toFixed(1)}`).join(" ");
    const fcastPath = bridgePts.map((p, i) => `${i === 0 ? "M" : "L"} ${xAt(p.idx).toFixed(1)} ${yAt(p.y).toFixed(1)}`).join(" ");

    const ciPts = forecastPts.filter((p) => p.lo !== null && p.hi !== null);
    const ciPolygon =
      ciPts.length >= 2
        ? [
            ...ciPts.map((p) => `${xAt(p.idx).toFixed(1)},${yAt(p.hi!).toFixed(1)}`),
            ...[...ciPts].reverse().map((p) => `${xAt(p.idx).toFixed(1)},${yAt(p.lo!).toFixed(1)}`),
          ].join(" ")
        : "";

    const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => minV + t * span);

    return (
      <div className="chart-frame">
        <div className="row-between">
          <strong className="card-title">{spec.title}</strong>
          <div className="row-wrap">
            <span className="badge badge-info">Actual History</span>
            <span className="badge badge-modeled">AI.FORECAST (TimesFM 2.0 · 95% CI)</span>
          </div>
        </div>
        <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img" aria-label={spec.title}>
          {ticks.map((tv, idx) => {
            const py = yAt(tv);
            return (
              <g key={idx}>
                <line x1={padL} y1={py} x2={width - padR} y2={py} className="svg-grid-line" />
                <text x={padL - 8} y={py + 4} textAnchor="end" className="svg-label">
                  {formatCompactNumber(tv)}
                </text>
              </g>
            );
          })}
          <line x1={padL} y1={padT + plotH} x2={width - padR} y2={padT + plotH} className="svg-axis-line" />
          {ciPolygon && <polygon points={ciPolygon} className="svg-ci-area" />}
          {histPath && <path d={histPath} className="svg-line-actual" />}
          {fcastPath && <path d={fcastPath} className="svg-line-forecast" />}
          {pts.map((p) => (
            <circle
              key={p.idx}
              cx={xAt(p.idx)}
              cy={yAt(p.y)}
              r={p.isForecast ? 4 : 3}
              className={p.isForecast ? "svg-dot-forecast" : "svg-dot-actual"}
            >
              <title>{`${p.label}: ${formatCompactNumber(p.y)}`}</title>
            </circle>
          ))}
          {pts
            .filter((_, i) => i === 0 || i === pts.length - 1 || i % Math.max(1, Math.floor(pts.length / 6)) === 0)
            .map((p) => (
              <text key={p.idx} x={xAt(p.idx)} y={height - 14} textAnchor="middle" className="svg-label">
                {p.label}
              </text>
            ))}
        </svg>
      </div>
    );
  }

  // Bar & Variance Waterfall Chart
  const slice = rows.slice(0, 12);
  const yKey = spec.y_keys[0];
  const items = slice.map((r) => ({
    label: shortLabel(r[spec.x_key], 14),
    fullLabel: String(r[spec.x_key] ?? ""),
    val: toNum(r[yKey]) ?? 0,
  }));

  const minV = Math.min(0, ...items.map((x) => x.val));
  const maxV = Math.max(0, ...items.map((x) => x.val), 1);
  const span = Math.max(1e-6, maxV - minV);
  const yAt = (v: number) => padT + plotH - ((v - minV) / span) * plotH;
  const zeroY = yAt(0);
  const slotW = plotW / Math.max(1, items.length);
  const barW = Math.min(44, Math.max(14, slotW * 0.62));
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => minV + t * span);

  return (
    <div className="chart-frame">
      <div className="row-between">
        <strong className="card-title">{spec.title}</strong>
        <span className="badge">{yKey}</span>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img" aria-label={spec.title}>
        {ticks.map((tv, idx) => {
          const py = yAt(tv);
          return (
            <g key={idx}>
              <line x1={padL} y1={py} x2={width - padR} y2={py} className="svg-grid-line" />
              <text x={padL - 8} y={py + 4} textAnchor="end" className="svg-label">
                {formatCompactNumber(tv)}
              </text>
            </g>
          );
        })}
        <line x1={padL} y1={zeroY} x2={width - padR} y2={zeroY} className="svg-axis-line" />
        {items.map((it, idx) => {
          const cx = padL + idx * slotW + slotW / 2;
          const topY = it.val >= 0 ? yAt(it.val) : zeroY;
          const h = Math.max(2, Math.abs(yAt(it.val) - zeroY));
          const barClass =
            spec.chart_type === "waterfall" || minV < 0
              ? it.val >= 0
                ? "svg-bar-pos"
                : "svg-bar-neg"
              : "svg-bar-primary";
          return (
            <g key={`${it.fullLabel}-${idx}`}>
              <rect x={cx - barW / 2} y={topY} width={barW} height={h} rx={4} className={barClass}>
                <title>{`${it.fullLabel}: ${formatCompactNumber(it.val)}`}</title>
              </rect>
              <text
                x={cx}
                y={it.val >= 0 ? topY - 5 : topY + h + 12}
                textAnchor="middle"
                className="svg-value-label"
              >
                {formatCompactNumber(it.val)}
              </text>
              <text x={cx} y={height - 14} textAnchor="middle" className="svg-label">
                {it.label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function ShapleyWaterfall({
  attributions,
  customerId,
}: {
  attributions: ShapleyFeatureAttribution[];
  customerId: string;
}) {
  const width = 620;
  const rowH = 34;
  const padL = 190;
  const padR = 76;
  const padT = 18;
  const height = padT + Math.max(1, attributions.length) * rowH + 18;
  const plotW = width - padL - padR;
  const midX = padL + plotW / 2;
  const maxAbs = Math.max(0.05, ...attributions.map((a) => Math.abs(a.attribution)));

  return (
    <div className="chart-frame">
      <div className="row-between">
        <strong className="card-title">BQML ML.EXPLAIN_PREDICT Shapley Waterfall ({customerId})</strong>
        <div className="row-wrap">
          <span className="badge badge-danger">+ Increases Churn Risk</span>
          <span className="badge badge-verified">- Protective Retention Driver</span>
        </div>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img" aria-label={`Shapley waterfall for ${customerId}`}>
        <line x1={midX} y1={padT - 4} x2={midX} y2={height - 8} className="svg-axis-line" />
        {attributions.map((a, idx) => {
          const y = padT + idx * rowH + 6;
          const barLen = Math.max(6, (Math.abs(a.attribution) / maxAbs) * (plotW / 2 - 8));
          const isRisk = a.attribution >= 0;
          const bx = isRisk ? midX : midX - barLen;
          return (
            <g key={`${a.feature}-${idx}`}>
              <text x={padL - 10} y={y + 14} textAnchor="end" className="svg-label">
                {`${a.feature}: ${shortLabel(a.feature_value, 16)}`}
              </text>
              <rect
                x={bx}
                y={y}
                width={barLen}
                height={20}
                rx={4}
                className={isRisk ? "svg-bar-neg" : "svg-bar-pos"}
              />
              <text
                x={isRisk ? bx + barLen + 6 : bx - 6}
                y={y + 14}
                textAnchor={isRisk ? "start" : "end"}
                className="svg-value-label"
              >
                {`${a.attribution >= 0 ? "+" : ""}${a.attribution.toFixed(3)}`}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function DriftComparisonBars({ feature }: { feature: DriftFeatureScore }) {
  const width = 420;
  const height = 148;
  const padL = 36;
  const padR = 12;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const n = Math.max(1, feature.bin_labels.length);
  const maxP = Math.max(0.1, ...feature.baseline_bins, ...feature.live_bins);
  const slotW = plotW / n;
  const barW = Math.min(20, Math.max(8, slotW * 0.34));
  const yAt = (p: number) => padT + plotH - (p / maxP) * plotH;

  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img" aria-label={`Drift distribution for ${feature.feature}`}>
      <line x1={padL} y1={padT + plotH} x2={width - padR} y2={padT + plotH} className="svg-axis-line" />
      {feature.bin_labels.map((lbl, idx) => {
        const cx = padL + idx * slotW + slotW / 2;
        const bVal = feature.baseline_bins[idx] ?? 0;
        const lVal = feature.live_bins[idx] ?? 0;
        const bY = yAt(bVal);
        const lY = yAt(lVal);
        return (
          <g key={`${lbl}-${idx}`}>
            <rect
              x={cx - barW - 1}
              y={bY}
              width={barW}
              height={Math.max(2, padT + plotH - bY)}
              rx={3}
              className="svg-bar-secondary"
            >
              <title>{`Baseline ${lbl}: ${(bVal * 100).toFixed(1)}%`}</title>
            </rect>
            <rect
              x={cx + 1}
              y={lY}
              width={barW}
              height={Math.max(2, padT + plotH - lY)}
              rx={3}
              className="svg-bar-primary"
            >
              <title>{`Live ${lbl}: ${(lVal * 100).toFixed(1)}%`}</title>
            </rect>
            <text x={cx} y={height - 10} textAnchor="middle" className="svg-label">
              {shortLabel(lbl, 9)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
