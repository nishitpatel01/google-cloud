import { History } from "lucide-react";
import type { ReleasesPayload } from "../types";

interface Props {
  releases: ReleasesPayload | null;
}

export function ReleasesTab({ releases }: Props) {
  return (
    <div className="stack-md">
      <section className="card card-compact">
        <h2 className="card-title">
          <History size={16} /> Release Changelog
        </h2>
      </section>
      {(releases?.releases ?? []).map((rel) => (
        <section key={rel.version} className="card stack-xs">
          <div className="row-between">
            <h3 className="card-title">
              <span className="pill pill-accent mono">v{rel.version}</span> {rel.stage}
            </h3>
            <span className="mono muted">{rel.date}</span>
          </div>
          <ul className="release-list">
            {rel.highlights.map((h, i) => (
              <li key={i}>{h}</li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
