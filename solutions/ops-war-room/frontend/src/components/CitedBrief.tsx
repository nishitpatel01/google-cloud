import { parseBriefSegments, type CitationKind } from "../utils/format";

interface CitedBriefProps {
  text: string;
  verifiedIds: Set<string>;
  onSelectCitation: (kind: CitationKind, id: string) => void;
}

export function CitedBrief({ text, verifiedIds, onSelectCitation }: CitedBriefProps) {
  const segments = parseBriefSegments(text);

  return (
    <div className="brief-body">
      {segments.map((seg, idx) => {
        if (seg.type === "text") {
          return <span key={idx}>{seg.text}</span>;
        }
        const kind = seg.kind ?? "EVENT";
        const id = seg.id ?? "";
        const isVerified = verifiedIds.size === 0 || verifiedIds.has(id);
        return (
          <button
            key={idx}
            type="button"
            className={`cite-chip${isVerified ? "" : " cite-chip-unverified"}`}
            onClick={() => onSelectCitation(kind, id)}
            title={`Inspect ${kind} ${id}`}
          >
            {kind}: {id}
          </button>
        );
      })}
    </div>
  );
}
