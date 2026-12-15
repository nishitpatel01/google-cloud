import type { RefObject } from "react";
import type { NormalizedBBox } from "../types";

interface Props {
  feedMode: "simulated" | "camera";
  imageUrl: string;
  videoRef: RefObject<HTMLVideoElement | null>;
  canvasRef: RefObject<HTMLCanvasElement | null>;
  bboxes: NormalizedBBox[];
  selectedBBoxId: string | null;
  onSelectBBox: (bbox: NormalizedBBox) => void;
}

/**
 * Strict-CSP (style-src 'self') 16:9 Field Camera Viewer with clickable normalized [0..1]
 * bounding-box overlays rendered strictly via SVG geometry attributes and external CSS classes.
 */
export function CameraBBoxSVG({
  feedMode,
  imageUrl,
  videoRef,
  canvasRef,
  bboxes,
  selectedBBoxId,
  onSelectBBox,
}: Props) {
  const W = 640;
  const H = 360;

  return (
    <div className="camera-stage">
      {feedMode === "camera" && (
        <video
          ref={videoRef}
          className="camera-video"
          autoPlay
          playsInline
          muted
        />
      )}
      <canvas ref={canvasRef} width={W} height={H} className="camera-hidden-canvas" />
      <svg
        className="bbox-svg-canvas"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label="Field inspection camera feed with clickable safety bounding boxes"
      >
        {feedMode === "simulated" && imageUrl && (
          <image href={imageUrl} x={0} y={0} width={W} height={H} preserveAspectRatio="xMidYMid meet" />
        )}
        {bboxes.map((box) => {
          const x = Math.round(box.x1 * W);
          const y = Math.round(box.y1 * H);
          const w = Math.max(16, Math.round((box.x2 - box.x1) * W));
          const h = Math.max(16, Math.round((box.y2 - box.y1) * H));
          const isActive = box.box_id === selectedBBoxId;
          const shortLabel = box.label.length > 26 ? `${box.label.slice(0, 25)}…` : box.label;
          const tagW = Math.min(w + 90, Math.max(72, shortLabel.length * 6.5 + 14));
          const tagY = y >= 22 ? y - 20 : y + 4;
          const tagX = Math.min(x, W - tagW - 4);
          return (
            <g
              key={box.box_id}
              className="bbox-group"
              onClick={() => onSelectBBox(box)}
              role="button"
              tabIndex={0}
              aria-label={`Select bounding box ${box.label}`}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelectBBox(box);
                }
              }}
            >
              <title>{`${box.box_id} [${box.severity.toUpperCase()}]: ${box.label}`}</title>
              <rect
                x={x}
                y={y}
                width={w}
                height={h}
                rx={4}
                className={`bbox-rect bbox-${box.severity}${isActive ? " bbox-active" : ""}`}
              />
              <rect
                x={Math.max(4, tagX)}
                y={tagY}
                width={tagW}
                height={18}
                rx={4}
                className={`bbox-tag-bg bbox-tag-${box.severity}`}
              />
              <text x={Math.max(4, tagX) + 6} y={tagY + 12.5} className="bbox-tag-text">
                {shortLabel}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
