import type { VehicleRoutePlan } from "../types";
import { formatMinHHMM } from "../types";

interface Props {
  routes: VehicleRoutePlan[];
  selectedVehicleId: string | null;
  selectedStopId: string | null;
  onSelectStop: (stopId: string | null) => void;
}

/** Strict-CSP SVG Staff & Vehicle Gantt Shift Timeline (drive legs, breaks, service blocks, return). */
export function GanttTimelineSVG({ routes, selectedVehicleId, selectedStopId, onSelectStop }: Props) {
  if (routes.length === 0) {
    return <div className="muted">No shift timeline available for this scenario.</div>;
  }

  const W = 820;
  const labelW = 148;
  const padR = 24;
  const padT = 28;
  const laneH = 44;
  const H = padT + routes.length * laneH + 18;

  const minShift = Math.min(...routes.map((r) => r.shift_start_min));
  const maxShift = Math.max(...routes.map((r) => Math.max(r.shift_end_min, r.return_arrival_min)));
  const startMin = Math.floor(minShift / 60) * 60;
  const endMin = Math.ceil(Math.max(maxShift, startMin + 480) / 60) * 60;
  const spanMin = Math.max(120, endMin - startMin);
  const trackW = W - labelW - padR;

  const toX = (m: number) => labelW + ((m - startMin) / spanMin) * trackW;
  const toW = (dur: number) => Math.max(2, (dur / spanMin) * trackW);

  const hours: number[] = [];
  for (let m = startMin; m <= endMin; m += 60) hours.push(m);

  return (
    <div className="stack-sm">
      <svg
        className="gantt-svg"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label="Staff and vehicle Gantt shift timeline"
      >
        {/* Hour gridlines */}
        {hours.map((m) => {
          const x = toX(m);
          return (
            <g key={m}>
              <line x1={x} y1={padT - 4} x2={x} y2={H - 12} className="map-grid-line" />
              <text x={x} y={16} textAnchor="middle" className="map-axis-label">
                {formatMinHHMM(m)}
              </text>
            </g>
          );
        })}

        {routes.map((r, rIdx) => {
          const y = padT + rIdx * laneH;
          const colorIdx = rIdx % 6;
          const isDim = selectedVehicleId !== null && selectedVehicleId !== r.vehicle_id;
          return (
            <g key={r.vehicle_id} className={isDim ? "map-route-dim" : ""}>
              <text x={10} y={y + 18} className="gantt-lane-label">
                {r.vehicle_id}
              </text>
              <text x={10} y={y + 31} className="gantt-lane-sub">
                {r.total_miles.toFixed(1)} mi · {r.stops.length} stop{r.stops.length === 1 ? "" : "s"}
              </text>

              {/* Shift background window */}
              <rect
                x={toX(r.shift_start_min)}
                y={y + 8}
                width={toW(r.shift_end_min - r.shift_start_min)}
                height={26}
                rx={5}
                className="gantt-shift-bg"
              />

              {r.stops.map((s) => {
                const driveStart = s.arrival_min - s.drive_min_from_prev;
                const isSel = selectedStopId === s.stop_id;
                const svcW = toW(s.service_end_min - s.service_start_min);
                return (
                  <g key={s.stop_id}>
                    {s.break_min_before > 0 && (
                      <rect
                        x={toX(driveStart - s.break_min_before)}
                        y={y + 13}
                        width={toW(s.break_min_before)}
                        height={16}
                        rx={3}
                        className="gantt-break-bar"
                      >
                        <title>Mandatory {s.break_min_before}m rest break</title>
                      </rect>
                    )}
                    {s.drive_min_from_prev > 0 && (
                      <rect
                        x={toX(driveStart)}
                        y={y + 15}
                        width={toW(s.drive_min_from_prev)}
                        height={12}
                        rx={2}
                        className="gantt-drive-bar"
                      >
                        <title>
                          Drive {s.drive_min_from_prev.toFixed(0)}m ({s.drive_miles_from_prev.toFixed(1)} mi)
                        </title>
                      </rect>
                    )}
                    <rect
                      x={toX(s.service_start_min)}
                      y={y + 10}
                      width={Math.max(10, svcW)}
                      height={22}
                      rx={4}
                      className={`gantt-stop-bar route-fill-${colorIdx}${isSel ? " gantt-stop-selected" : ""}`}
                      onClick={() => onSelectStop(isSel ? null : s.stop_id)}
                    >
                      <title>
                        {s.stop_id}: {s.location_name} ({formatMinHHMM(s.service_start_min)}–{formatMinHHMM(s.service_end_min)})
                      </title>
                    </rect>
                    {svcW >= 34 && (
                      <text x={toX(s.service_start_min) + 4} y={y + 24} className="gantt-stop-text">
                        {s.stop_id.replace("-URG-", "!")}
                      </text>
                    )}
                  </g>
                );
              })}

              {/* Return-to-depot leg */}
              {r.stops.length > 0 && r.return_drive_min > 0 && (
                <rect
                  x={toX(r.stops[r.stops.length - 1].service_end_min)}
                  y={y + 15}
                  width={toW(r.return_drive_min)}
                  height={12}
                  rx={2}
                  className="gantt-drive-bar"
                >
                  <title>Return to depot ({r.return_drive_min.toFixed(0)}m)</title>
                </rect>
              )}
            </g>
          );
        })}
      </svg>

      <div className="row-wrap muted">
        <span className="citation-chip">Colored Bar = Service Visit</span>
        <span className="citation-chip">Slate Bar = Driving Leg</span>
        <span className="citation-chip">Amber Bar = Mandatory 30m Break</span>
      </div>
    </div>
  );
}
