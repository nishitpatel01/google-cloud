import type { NormalizedBBox } from "../types";

interface Props {
  imageUrl: string;
  alt: string;
  width?: number;
  height?: number;
  bboxes: NormalizedBBox[];
  groundTruthBboxes?: NormalizedBBox[];
  showDefects: boolean;
  showOcr: boolean;
  showObjects: boolean;
  showGroundTruth: boolean;
  selectedLabel: string | null;
  onSelectLabel?: (label: string | null) => void;
}

/** Strict-CSP pure-SVG inspection canvas with normalized [ymin, xmin, ymax, xmax] bounding boxes. */
export function InspectionBBoxSVG({
  imageUrl,
  alt,
  width = 640,
  height = 400,
  bboxes,
  groundTruthBboxes = [],
  showDefects,
  showOcr,
  showObjects,
  showGroundTruth,
  selectedLabel,
  onSelectLabel,
}: Props) {
  const W = width > 0 ? width : 640;
  const H = height > 0 ? height : 400;

  const visibleBoxes: Array<{ box: NormalizedBBox; key: string; kind: string }> = [];

  bboxes.forEach((box, idx) => {
    if (box.source === "cloud_vision_object") {
      if (showObjects) visibleBoxes.push({ box, key: `obj-${idx}`, kind: "object" });
    } else if (box.source === "cloud_vision_ocr") {
      if (showOcr) visibleBoxes.push({ box, key: `ocr-${idx}`, kind: "ocr" });
    } else if (showDefects) {
      visibleBoxes.push({
        box,
        key: `def-${idx}`,
        kind: box.severity === "CRITICAL" ? "critical" : "minor",
      });
    }
  });

  if (showGroundTruth) {
    groundTruthBboxes.forEach((box, idx) => {
      visibleBoxes.push({ box, key: `gt-${idx}`, kind: "gt" });
    });
  }

  return (
    <svg
      className="inspection-svg"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label={alt}
    >
      <image href={imageUrl} x={0} y={0} width={W} height={H} preserveAspectRatio="xMidYMid meet" />
      {visibleBoxes.map(({ box, key, kind }) => {
        const x = box.xmin * W;
        const y = box.ymin * H;
        const bw = Math.max(4, (box.xmax - box.xmin) * W);
        const bh = Math.max(4, (box.ymax - box.ymin) * H);
        const isSelected = Boolean(selectedLabel && box.label === selectedLabel);
        const rectClass = `bbox-${kind}${isSelected ? " bbox-selected" : ""}`;
        const tagText =
          kind === "gt"
            ? `GT:${box.label}`
            : kind === "ocr"
              ? box.label.replace(/^OCR:/, "")
              : `${box.label} ${Math.round(box.confidence * 100)}%`;
        const tagW = Math.min(W - x, Math.max(42, tagText.length * 6.0 + 10));
        const tagY = y >= 17 ? y - 16 : y + 1;
        const showTag = kind !== "ocr" || isSelected;

        return (
          <g
            key={key}
            className="bbox-group"
            onClick={() => onSelectLabel?.(isSelected ? null : box.label)}
          >
            <title>
              {box.label} ({box.source}, {Math.round(box.confidence * 100)}%)
            </title>
            <rect x={x} y={y} width={bw} height={bh} rx={2} className={rectClass} />
            {showTag && (
              <>
                <rect x={x} y={tagY} width={tagW} height={15} rx={2} className={`bbox-tag-${kind}`} />
                <text x={x + 4} y={tagY + 11} className="bbox-tag-text">
                  {tagText.slice(0, 28)}
                </text>
              </>
            )}
          </g>
        );
      })}
    </svg>
  );
}
