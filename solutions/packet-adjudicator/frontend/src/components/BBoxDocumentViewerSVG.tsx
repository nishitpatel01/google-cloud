import type { NormalizedBBox } from "../types";

interface Props {
  imageUrl: string;
  bboxes: NormalizedBBox[];
  selectedBBoxId: string | null;
  onSelectBBox: (bbox: NormalizedBBox) => void;
}

/**
 * Strict-CSP (<style-src 'self'>) interactive PDF page viewer with clickable normalized [0..1]
 * bounding-box overlays rendered purely with SVG geometry attributes + external CSS classes.
 */
export function BBoxDocumentViewerSVG({
  imageUrl,
  bboxes,
  selectedBBoxId,
  onSelectBBox,
}: Props) {
  const W = 1000;
  const H = 1294; // US Letter aspect ratio (612x792)

  return (
    <div className="bbox-stage">
      <svg
        className="bbox-svg-canvas"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label="Interactive document page with clickable bounding-box citations"
      >
        <image href={imageUrl} x={0} y={0} width={W} height={H} preserveAspectRatio="xMidYMid meet" />
        {bboxes.map((box) => {
          const x = Math.round(box.x1 * W);
          const y = Math.round(box.y1 * H);
          const w = Math.max(12, Math.round((box.x2 - box.x1) * W));
          const h = Math.max(12, Math.round((box.y2 - box.y1) * H));
          const isActive = box.bbox_id === selectedBBoxId;
          const sevClass = `bbox-${box.severity}`;
          return (
            <g key={box.bbox_id} onClick={() => onSelectBBox(box)}>
              <title>{`${box.bbox_id}: ${box.label} (${box.bbox_source})`}</title>
              <rect
                x={x}
                y={y}
                width={w}
                height={h}
                rx={4}
                className={`bbox-rect ${sevClass}${isActive ? " bbox-active" : ""}`}
              />
            </g>
          );
        })}
      </svg>
    </div>
  );
}
