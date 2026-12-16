import { ExternalLink, MapPin } from "lucide-react";
import type { ScheduledStopLeg, VehicleRoutePlan, VisitStop } from "../types";
import { formatMinHHMM } from "../types";

interface Props {
  metroArea: string;
  routes: VehicleRoutePlan[];
  isBaseline: boolean;
  selectedVehicleId: string | null;
  selectedStopId: string | null;
  unassignedStops: VisitStop[];
  onSelectStop: (stopId: string | null) => void;
}

function mercatorY(lat: number): number {
  const rad = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
  return Math.log(Math.tan(Math.PI / 4 + rad / 2));
}

/** Strict-CSP Mercator-projected SVG Route Map with clickable stops & Google Maps attribution. */
export function RouteMapSVG({
  metroArea,
  routes,
  isBaseline,
  selectedVehicleId,
  selectedStopId,
  unassignedStops,
  onSelectStop,
}: Props) {
  const W = 820;
  const H = 410;
  const padL = 56;
  const padR = 46;
  const padT = 36;
  const padB = 42;

  const allPts: Array<{ lat: number; lng: number }> = [];
  for (const r of routes) {
    allPts.push({ lat: r.depot_lat, lng: r.depot_lng });
    for (const s of r.stops) {
      allPts.push({ lat: s.lat, lng: s.lng });
    }
  }
  for (const u of unassignedStops) {
    allPts.push({ lat: u.lat, lng: u.lng });
  }

  if (allPts.length === 0) {
    return (
      <div className="notice-box">
        No active route coordinates for this scenario (blocked or awaiting optimization).
      </div>
    );
  }

  const lats = allPts.map((p) => p.lat);
  const lngs = allPts.map((p) => p.lng);
  const rawMinLng = Math.min(...lngs);
  const rawMaxLng = Math.max(...lngs);
  const rawMinMy = Math.min(...lats.map(mercatorY));
  const rawMaxMy = Math.max(...lats.map(mercatorY));
  const rawSpanLng = Math.max(0.02, rawMaxLng - rawMinLng);
  const rawSpanMy = Math.max(0.0004, rawMaxMy - rawMinMy);
  const minLng = rawMinLng - rawSpanLng * 0.06;
  const maxLng = rawMaxLng + rawSpanLng * 0.06;
  const minMy = rawMinMy - rawSpanMy * 0.08;
  const maxMy = rawMaxMy + rawSpanMy * 0.08;
  const spanLng = maxLng - minLng;
  const spanMy = maxMy - minMy;

  const proj = (lat: number, lng: number): { x: number; y: number } => {
    const x = padL + ((lng - minLng) / spanLng) * (W - padL - padR);
    const y = padT + ((maxMy - mercatorY(lat)) / spanMy) * (H - padT - padB);
    return { x, y };
  };

  let selectedLeg: { leg: ScheduledStopLeg; route: VehicleRoutePlan; colorIdx: number } | null = null;
  routes.forEach((r, idx) => {
    for (const s of r.stops) {
      if (s.stop_id === selectedStopId) {
        selectedLeg = { leg: s, route: r, colorIdx: idx % 6 };
      }
    }
  });
  const chosenLeg = selectedLeg as { leg: ScheduledStopLeg; route: VehicleRoutePlan; colorIdx: number } | null;

  // Deduplicate depot diamond markers
  const depots = new Map<string, { lat: number; lng: number; name: string }>();
  for (const r of routes) {
    const key = `${r.depot_lat.toFixed(4)},${r.depot_lng.toFixed(4)}`;
    if (!depots.has(key)) depots.set(key, { lat: r.depot_lat, lng: r.depot_lng, name: r.depot_name });
  }

  const rawMinLat = Math.min(...lats);
  const rawMaxLat = Math.max(...lats);
  const rawSpanLat = Math.max(0.015, rawMaxLat - rawMinLat);
  const minLat = rawMinLat - rawSpanLat * 0.08;
  const maxLat = rawMaxLat + rawSpanLat * 0.08;

  return (
    <div className="stack-sm">
      <svg
        className="map-svg"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`Mercator route map for ${metroArea}`}
      >
        {/* Cartographic graticule */}
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const x = padL + t * (W - padL - padR);
          const y = padT + t * (H - padT - padB);
          const lngLbl = (minLng + t * spanLng).toFixed(3);
          const latLbl = (maxLat - t * (maxLat - minLat)).toFixed(3);
          return (
            <g key={t}>
              <line x1={x} y1={padT} x2={x} y2={H - padB} className="map-grid-line" />
              <line x1={padL} y1={y} x2={W - padR} y2={y} className="map-grid-line" />
              <text x={x} y={H - 18} textAnchor="middle" className="map-axis-label">
                {lngLbl}°
              </text>
              <text x={padL - 8} y={y + 3} textAnchor="end" className="map-axis-label">
                {latLbl}°
              </text>
            </g>
          );
        })}

        <text x={padL} y={20} className="map-pin-label">
          {metroArea} · {isBaseline ? "Unoptimized Baseline" : "Optimized & Verified Routes"}
        </text>

        {/* Route polylines */}
        {routes.map((r, rIdx) => {
          if (r.stops.length === 0) return null;
          const colorIdx = rIdx % 6;
          const isDim = selectedVehicleId !== null && selectedVehicleId !== r.vehicle_id;
          const depotPt = proj(r.depot_lat, r.depot_lng);
          const stopPts = r.stops.map((s) => proj(s.lat, s.lng));
          const fwdPoints = [depotPt, ...stopPts].map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
          const lastPt = stopPts[stopPts.length - 1];
          return (
            <g key={r.vehicle_id} className={isDim ? "map-route-dim" : ""}>
              <polyline
                points={fwdPoints}
                className={`map-route-line route-stroke-${colorIdx}${isBaseline ? " map-route-baseline" : ""}`}
              />
              <line
                x1={lastPt.x}
                y1={lastPt.y}
                x2={depotPt.x}
                y2={depotPt.y}
                className={`map-route-line map-route-return route-stroke-${colorIdx}`}
              />
            </g>
          );
        })}

        {/* Depot diamonds */}
        {Array.from(depots.entries()).map(([key, d]) => {
          const p = proj(d.lat, d.lng);
          const pts = `${p.x},${p.y - 10} ${p.x + 10},${p.y} ${p.x},${p.y + 10} ${p.x - 10},${p.y}`;
          return (
            <g key={key}>
              <polygon points={pts} className="map-depot" />
              <rect x={p.x + 12} y={p.y - 10} width={52} height={18} rx={4} className="map-pin-label-bg" />
              <text x={p.x + 17} y={p.y + 3} className="map-pin-label">
                DEPOT
              </text>
            </g>
          );
        })}

        {/* Stop pins */}
        {routes.map((r, rIdx) => {
          const colorIdx = rIdx % 6;
          const isDim = selectedVehicleId !== null && selectedVehicleId !== r.vehicle_id;
          return r.stops.map((s, sIdx) => {
            const p = proj(s.lat, s.lng);
            const isSel = selectedStopId === s.stop_id;
            const flipLeft = p.x > W - 180;
            const lblX = flipLeft ? p.x - 14 : p.x + 14;
            const shortLbl = s.stop_id;
            const boxW = Math.max(46, shortLbl.length * 6.8 + 10);
            const boxX = flipLeft ? lblX - boxW : lblX;
            return (
              <g
                key={`${r.vehicle_id}-${s.stop_id}`}
                className={`map-pin-group${isDim ? " map-route-dim" : ""}`}
                onClick={() => onSelectStop(isSel ? null : s.stop_id)}
              >
                {s.is_urgent_insertion && (
                  <circle cx={p.x} cy={p.y} r={14} className="map-pin-urgent-ring" />
                )}
                <circle
                  cx={p.x}
                  cy={p.y}
                  r={isSel ? 11.5 : 9.5}
                  className={`map-pin-circle route-fill-${colorIdx}${isSel ? " map-pin-selected" : ""}`}
                />
                <text x={p.x} y={p.y} className="map-pin-num">
                  {sIdx + 1}
                </text>
                <rect x={boxX} y={p.y - 18} width={boxW} height={15} rx={3} className="map-pin-label-bg" />
                <text
                  x={flipLeft ? lblX - 5 : lblX + 5}
                  y={p.y - 7}
                  textAnchor={flipLeft ? "end" : "start"}
                  className="map-pin-label"
                >
                  {shortLbl}
                </text>
              </g>
            );
          });
        })}

        {/* Unassigned conflict stops */}
        {unassignedStops.map((u) => {
          const p = proj(u.lat, u.lng);
          return (
            <g key={u.stop_id}>
              <circle cx={p.x} cy={p.y} r={13} className="map-pin-urgent-ring" />
              <circle cx={p.x} cy={p.y} r={8.5} className="map-pin-circle bar-tier1" />
              <text x={p.x} y={p.y} className="map-pin-num">
                !
              </text>
              <text x={p.x + 15} y={p.y + 4} className="map-pin-label">
                {u.stop_id} (HELD)
              </text>
            </g>
          );
        })}
      </svg>

      {chosenLeg && (
        <div className="notice-box row-between">
          <div className="row-wrap">
            <span className={`swatch swatch-${chosenLeg.colorIdx}`} />
            <strong>
              {chosenLeg.leg.stop_id}: {chosenLeg.leg.title}
            </strong>
            <span className="muted">
              {chosenLeg.leg.location_name} · {chosenLeg.route.vehicle_id} · Service{" "}
              {formatMinHHMM(chosenLeg.leg.service_start_min)}–{formatMinHHMM(chosenLeg.leg.service_end_min)} (Win{" "}
              {formatMinHHMM(chosenLeg.leg.window_open_min)}–{formatMinHHMM(chosenLeg.leg.window_close_min)}) ·{" "}
              {chosenLeg.leg.drive_miles_from_prev.toFixed(1)} mi / {chosenLeg.leg.drive_min_from_prev.toFixed(0)}m
            </span>
          </div>
          {chosenLeg.leg.google_maps_uri && (
            <a
              href={chosenLeg.leg.google_maps_uri}
              target="_blank"
              rel="noopener noreferrer"
              className="citation-chip"
            >
              <MapPin size={12} /> Open in Google Maps <ExternalLink size={11} />
            </a>
          )}
        </div>
      )}

      <div className="row-between">
        <span className="maps-attribution" translate="no">
          <MapPin size={12} /> Powered by Google Maps Platform · Map data © Google
        </span>
        <div className="row-wrap">
          {routes
            .map((r, rIdx) => ({ r, rIdx }))
            .filter(({ r }) => r.stops.length > 0 && r.google_maps_directions_uri)
            .map(({ r, rIdx }) => (
              <a
                key={r.vehicle_id}
                href={r.google_maps_directions_uri}
                target="_blank"
                rel="noopener noreferrer"
                className="citation-chip"
              >
                <span className={`swatch swatch-${rIdx % 6}`} />
                {r.vehicle_id} Directions <ExternalLink size={10} />
              </a>
            ))}
        </div>
      </div>
    </div>
  );
}
