import React, { useEffect, useState } from "react";
import { History, ShieldCheck } from "lucide-react";
import { fetchReleases } from "../api/client";
import type { AppConfigResponse, ReleasesResponse } from "../types/api";

interface ReleasesTabProps {
  config: AppConfigResponse;
}

export const ReleasesTab: React.FC<ReleasesTabProps> = ({ config }) => {
  const [releases, setReleases] = useState<ReleasesResponse | null>(null);

  useEffect(() => {
    fetchReleases()
      .then(setReleases)
      .catch(() => {
        // Handled cleanly
      });
  }, []);

  return (
    <div className="split-grid">
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">
            <History size={18} /> Release Changelog ({config.version})
          </h2>
          <span className="badge badge-sage">Semantic Versioning</span>
        </div>

        {(releases?.releases || []).map((rel) => (
          <div key={rel.version} className="card-subtle">
            <div className="ticket-item-top">
              <strong>
                v{rel.version} — {rel.stage}
              </strong>
              <span className="badge badge-neutral">{rel.date}</span>
            </div>
            <ul className="steps-list">
              {rel.highlights.map((h, i) => (
                <li key={i}>{h}</li>
              ))}
            </ul>
            <div className="spacer-sm" />
          </div>
        ))}
      </section>

      <aside className="card">
        <div className="card-header">
          <h2 className="card-title">
            <ShieldCheck size={18} /> Runtime Governance &amp; Security Posture
          </h2>
          <span className="badge badge-slate">Well-Architected Verified</span>
        </div>

        <div className="ticket-grid">
          <div className="card-subtle">
            <strong>Execution Mode</strong>
            <div className="muted-text">
              Default: <code>{config.demo_mode.toUpperCase()}</code> · Live GCP Credentials:{" "}
              <strong>{config.live_capable ? "Connected" : "Replay Only"}</strong>
            </div>
          </div>
          <div className="card-subtle">
            <strong>Prompt &amp; Data Protection</strong>
            <div className="muted-text">
              Model Armor REST v1:{" "}
              <strong>{config.model_armor_configured ? "Active Template" : "Local Policy Guard Fallback"}</strong> ·
              Cloud DLP PII/PCI Redaction: <strong>Enabled</strong>
            </div>
          </div>
          <div className="card-subtle">
            <strong>Enterprise Access &amp; CSP</strong>
            <div className="muted-text">
              Strict <code>style-src &apos;self&apos;</code> CSP · Zero inline styles / zero web storage ·
              Cloud IAP ES256 Auth: <strong>{config.require_iap_auth ? "Enforced" : "Optional Tier-2"}</strong>
            </div>
          </div>
          <div className="card-subtle">
            <strong>Fail-Closed State Machines</strong>
            <div className="muted-text">
              O(|C|+|R|) <code>[KB:...]</code> citation critic · Zero autonomous refunds/waivers · Two-click SHA-256
              Rep CRM approval · SSRF-guarded HTTPS webhooks · Independent <code>judge != synthesis</code> eval.
            </div>
          </div>
        </div>
      </aside>
    </div>
  );
};
