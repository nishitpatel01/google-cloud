import { History } from "lucide-react";
import type { ReleasesPayload } from "../types";

interface Props {
  releases: ReleasesPayload | null;
}

export function ReleasesTab({ releases }: Props) {
  const items = releases?.releases || [];
  return (
    <div className="stack-md">
      <section className="card">
        <h2 className="card-title">
          <History size={16} /> Release Changelog
        </h2>
        <p className="card-subtitle">
          Verified version milestones for {releases?.solution_name || "Live Field-Technician Visual Copilot & Safety Guardian"}.
        </p>
      </section>

      {items.map((rel) => (
        <article key={rel.version} className="card">
          <div className="row-between">
            <h3 className="card-title">
              <span className="pill pill-accent">v{rel.version}</span> {rel.stage}
            </h3>
            <span className="mono muted">{rel.date}</span>
          </div>
          <ul className="release-list">
            {rel.highlights.map((hl, idx) => (
              <li key={idx}>{hl}</li>
            ))}
          </ul>
        </article>
      ))}
    </div>
  );
}
