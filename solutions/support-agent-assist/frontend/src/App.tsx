import React, { useEffect, useState } from "react";
import {
  BarChart3,
  FileUp,
  GraduationCap,
  Headphones,
  History,
  Scale,
  Sparkles,
} from "lucide-react";
import { fetchConfig, fetchPackDetail, fetchPacks } from "./api/client";
import { ByoKbTab } from "./components/ByoKbTab";
import { CoachTab } from "./components/CoachTab";
import { CompareTab } from "./components/CompareTab";
import { ReleasesTab } from "./components/ReleasesTab";
import { RoiBenchmarksTab } from "./components/RoiBenchmarksTab";
import { SupportSplitTab } from "./components/SupportSplitTab";
import type {
  AppConfigResponse,
  DemoMode,
  PackDetail,
  PackSummary,
  ReplaySpeed,
} from "./types/api";

type TabId = "support" | "coach" | "compare" | "byo" | "roi" | "releases";

export const App: React.FC = () => {
  const [config, setConfig] = useState<AppConfigResponse | null>(null);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [activePackId, setActivePackId] = useState<string>("telecom_device_vision");
  const [packDetail, setPackDetail] = useState<PackDetail | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>("support");

  const [mode, setMode] = useState<DemoMode>("replay");
  const [speed, setSpeed] = useState<ReplaySpeed>("4x");
  const [synthesisModel, setSynthesisModel] = useState<string>("gemini-4-hydrogen");
  const [bootError, setBootError] = useState<string>("");

  useEffect(() => {
    Promise.all([fetchConfig(), fetchPacks()])
      .then(([cfg, packList]) => {
        setConfig(cfg);
        setPacks(packList);
        setMode(cfg.demo_mode);
        setSynthesisModel(cfg.default_synthesis_model || "gemini-4-hydrogen");
        const initial =
          packList.find((p) => p.pack_id === "telecom_device_vision")?.pack_id ||
          packList[0]?.pack_id ||
          "";
        if (initial) setActivePackId(initial);
      })
      .catch((err) => setBootError((err as Error).message));
  }, []);

  const refreshPackDetail = (pid: string) => {
    if (!pid) return;
    fetchPackDetail(pid)
      .then(setPackDetail)
      .catch((err) => setBootError((err as Error).message));
  };

  useEffect(() => {
    refreshPackDetail(activePackId);
  }, [activePackId]);

  const synthModels = (config?.models || []).filter((m) => m.supports_synthesis);

  const tabs: Array<{ id: TabId; label: string; icon: React.ReactNode }> = [
    { id: "support", label: "Split-Screen Support & Rep Assist", icon: <Headphones size={15} /> },
    { id: "coach", label: "SOP Mastery Coach", icon: <GraduationCap size={15} /> },
    { id: "compare", label: "AI Comparison", icon: <Scale size={15} /> },
    { id: "byo", label: "BYO KB & SOPs", icon: <FileUp size={15} /> },
    { id: "roi", label: "ROI & Benchmarks", icon: <BarChart3 size={15} /> },
    { id: "releases", label: "Releases", icon: <History size={15} /> },
  ];

  return (
    <div className="app-shell">
      <header className="top-header">
        <div className="header-inner">
          <div className="brand-block">
            <div className="brand-mark" aria-hidden="true">
              <Sparkles size={20} />
            </div>
            <div>
              <h1 className="brand-title">Omnichannel Support, Live Rep Assist &amp; SOP Coach</h1>
              <p className="brand-subtitle">
                Google ADK 2.16 · Vertex AI Gemini 4 Vision · BigQuery Hybrid RRF · Firestore · Cloud DLP · Model Armor
              </p>
            </div>
          </div>

          <div className="header-controls">
            <div className="control-group">
              <span className="control-label">Model</span>
              <select
                aria-label="Synthesis model"
                className="select-compact"
                value={synthesisModel}
                onChange={(e) => setSynthesisModel(e.target.value)}
              >
                {synthModels.map((m) => (
                  <option key={m.model_id} value={m.model_id}>
                    {m.model_id}
                  </option>
                ))}
              </select>
            </div>

            <div className="control-group">
              <span className="control-label">Mode</span>
              <div className="mode-toggle" role="group" aria-label="Execution mode">
                <button
                  type="button"
                  className={`mode-btn ${mode === "replay" ? "active" : ""}`}
                  onClick={() => setMode("replay")}
                >
                  Replay
                </button>
                <button
                  type="button"
                  className={`mode-btn ${mode === "live" ? "active" : ""}`}
                  onClick={() => setMode("live")}
                  disabled={!config?.live_capable}
                  title={
                    config?.live_capable
                      ? "Execute live on Vertex AI, BigQuery, Firestore & Cloud DLP"
                      : "Set GCP_PROJECT_ID to enable Live GCP execution"
                  }
                >
                  Live GCP
                </button>
              </div>
            </div>

            {mode === "replay" && (
              <div className="control-group">
                <span className="control-label">Speed</span>
                <select
                  aria-label="Replay speed"
                  className="select-compact"
                  value={speed}
                  onChange={(e) => setSpeed(e.target.value as ReplaySpeed)}
                >
                  <option value="1x">1x</option>
                  <option value="4x">4x</option>
                  <option value="instant">Instant</option>
                </select>
              </div>
            )}
          </div>
        </div>
      </header>

      <nav className="nav-strip" aria-label="Primary sections and industry packs">
        <div className="nav-inner">
          <div className="tabs-row" role="tablist">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={activeTab === t.id}
                className={`tab-btn ${activeTab === t.id ? "active" : ""}`}
                onClick={() => setActiveTab(t.id)}
              >
                {t.icon}
                {t.label}
              </button>
            ))}
          </div>

          <div className="pack-switcher" aria-label="Industry pack selector">
            {packs.map((p) => (
              <button
                key={p.pack_id}
                type="button"
                className={`pack-pill ${activePackId === p.pack_id ? "active" : ""}`}
                onClick={() => setActivePackId(p.pack_id)}
              >
                {p.industry}
              </button>
            ))}
          </div>
        </div>
      </nav>

      <main className="main-content">
        {bootError && <div className="alert-error">Failed to load backend configuration: {bootError}</div>}

        {packDetail && (
          <div className="pack-banner">
            <div>
              <h2 className="pack-banner-title">
                {packDetail.title} · <span className="badge badge-sage">{packDetail.public_data_badge}</span>
              </h2>
              <p className="pack-banner-tagline">
                Buyer Persona: <strong>{packDetail.persona}</strong> — {packDetail.tagline}
              </p>
            </div>
            <div className="kpi-chips">
              <div className="kpi-chip">
                <span className="kpi-chip-label">Manual Cost</span>
                <span className="kpi-chip-value">${packDetail.manual_ticket_cost_usd}/ticket</span>
              </div>
              <div className="kpi-chip">
                <span className="kpi-chip-label">Target Deflection</span>
                <span className="kpi-chip-value">{Math.round(packDetail.target_deflection_rate * 100)}%</span>
              </div>
              <div className="kpi-chip">
                <span className="kpi-chip-label">AHT Reduction</span>
                <span className="kpi-chip-value">{Math.round(packDetail.target_aht_reduction_rate * 100)}%</span>
              </div>
              <div className="kpi-chip">
                <span className="kpi-chip-label">Grounded Corpus</span>
                <span className="kpi-chip-value">{packDetail.kb_chunks.length} KB Chunks</span>
              </div>
            </div>
          </div>
        )}

        {packDetail && config && activeTab === "support" && (
          <SupportSplitTab
            pack={packDetail}
            mode={mode}
            speed={speed}
            synthesisModel={synthesisModel}
          />
        )}
        {packDetail && config && activeTab === "coach" && (
          <CoachTab pack={packDetail} mode={mode} synthesisModel={synthesisModel} />
        )}
        {packDetail && config && activeTab === "compare" && (
          <CompareTab
            pack={packDetail}
            models={config.models}
            mode={mode}
            speed={speed}
            synthesisModel={synthesisModel}
          />
        )}
        {packDetail && config && activeTab === "byo" && (
          <ByoKbTab
            pack={packDetail}
            mode={mode}
            onChunksChanged={() => refreshPackDetail(activePackId)}
          />
        )}
        {packDetail && config && activeTab === "roi" && (
          <RoiBenchmarksTab
            pack={packDetail}
            models={config.models}
            tcoModelIds={config.tco_model_ids}
          />
        )}
        {config && activeTab === "releases" && <ReleasesTab config={config} />}
      </main>

      <footer className="footer-bar">
        <div className="footer-inner">
          <span>
            Google Cloud Enterprise AI Accelerator · ACC-03 v{config?.version || "0.4.0"} · Tier-1 Serverless
          </span>
          <span>Strict CSP · Cloud DLP PII Redaction · Two-Click SHA-256 CRM Gate · Independent Eval</span>
        </div>
      </footer>
    </div>
  );
};

export default App;
