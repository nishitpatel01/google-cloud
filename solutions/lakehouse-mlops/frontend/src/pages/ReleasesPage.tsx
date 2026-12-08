import { History } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchReleases } from "../api/client";
import type { ReleasesResponse } from "../types/lakehouse";

export function ReleasesPage() {
  const [data, setData] = useState<ReleasesResponse | null>(null);

  useEffect(() => {
    fetchReleases()
      .then(setData)
      .catch(() => {
        // Keep null if offline
      });
  }, []);

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Product Delivery Log &amp; Release History</h1>
          <p className="page-subtitle">
            Versioned delivery milestones for ACC-02 Self-Correcting Agentic Lakehouse, BI &amp; MLOps CT.
          </p>
        </div>
      </div>

      {(data?.releases ?? []).map((rel) => (
        <section key={rel.version} className="card stack-sm">
          <div className="card-header">
            <h2 className="card-title">
              <History size={14} aria-hidden="true" />
              v{rel.version} · {rel.stage}
            </h2>
            <span className="badge badge-info">{rel.date}</span>
          </div>
          <ul className="finding-list">
            {rel.highlights.map((h, i) => (
              <li key={i}>{h}</li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
