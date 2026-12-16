import { History } from "lucide-react";
import type { ReleasesPayload } from "../types";

interface Props {
  releases: ReleasesPayload | null;
}

export function ReleasesTab({ releases }: Props) {
  if (!releases || releases.releases.length === 0) {
    return <div className="card muted">No release notes loaded.</div>;
  }

  return (
    <div className="stack-md">
      {releases.releases.map((rel) => (
        <article key={rel.version} className="card">
          <div className="row-between">
            <h2 className="card-title">
              <History size={16} /> v{rel.version} — {rel.stage}
            </h2>
            <span className="pill mono">{rel.date}</span>
          </div>
          <ul className="release-list">
            {rel.highlights.map((h, i) => (
              <li key={i}>{h}</li>
            ))}
          </ul>
        </article>
      ))}
    </div>
  );
}
