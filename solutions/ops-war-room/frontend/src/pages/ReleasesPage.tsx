import { History } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchReleases } from "../api/client";
import type { ReleasesResponse } from "../types/warroom";

export function ReleasesPage() {
  const [data, setData] = useState<ReleasesResponse | null>(null);

  useEffect(() => {
    fetchReleases()
      .then(setData)
      .catch(() => {
        // Fallback handled in UI
      });
  }, []);

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Product Delivery Log</h1>
          <p className="page-subtitle">
            Verified milestones for Operations &amp; Incident War Room backed by{" "}
            <span className="mono">GET /api/v1/releases</span>.
          </p>
        </div>
        {data && <span className="badge badge-verified">Current: v{data.current_version}</span>}
      </div>

      {data && data.releases.length > 0 ? (
        <div className="stack-md">
          {data.releases.map((rel) => (
            <article key={rel.version} className="card stack-sm">
              <div className="card-header">
                <h2 className="card-title">
                  <History size={15} aria-hidden="true" />
                  v{rel.version} · {rel.title}
                </h2>
                <div className="row-wrap">
                  <span className="badge badge-info">{rel.tag}</span>
                  <span className="badge">{rel.date}</span>
                </div>
              </div>
              <p className="page-subtitle">{rel.summary}</p>
              <ul>
                {rel.highlights.map((h) => (
                  <li key={h}>{h}</li>
                ))}
              </ul>
            </article>
          ))}
        </div>
      ) : (
        <div className="card">
          <p className="page-subtitle">Loading release history…</p>
        </div>
      )}
    </div>
  );
}
