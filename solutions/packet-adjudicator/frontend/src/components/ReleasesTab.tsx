import { History } from "lucide-react";
import type { ReleaseNote } from "../types";

interface Props {
  releases: ReleaseNote[];
}

export function ReleasesTab({ releases }: Props) {
  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">
          <History size={16} /> Release History (`solutions/packet-adjudicator`)
        </h2>
        <span className="badge badge-slate">{releases.length} Releases</span>
      </div>

      {releases.map((rel) => (
        <div key={rel.version} className="bbox-inspector">
          <div className="card-header">
            <strong>
              v{rel.version} — {rel.stage}
            </strong>
            <span className="badge badge-accent">{rel.date}</span>
          </div>
          <ul>
            {rel.highlights.map((h, i) => (
              <li key={i}>{h}</li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
