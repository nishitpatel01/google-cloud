import { useEffect, useState, type ReactNode } from "react";
import {
  BarChart3,
  FileSearch,
  FileUp,
  GitCompare,
  History,
  Monitor,
  Moon,
  Sparkles,
  Sun,
} from "lucide-react";
import { fetchConfig, fetchPacks, fetchReleases } from "./api";
import { CompareTab } from "./components/CompareTab";
import { IngestTab } from "./components/IngestTab";
import { ReleasesTab } from "./components/ReleasesTab";
import { ROIBenchmarksTab } from "./components/ROIBenchmarksTab";
import { SFTFactoryTab } from "./components/SFTFactoryTab";
import { WorkbenchTab } from "./components/WorkbenchTab";
import type {
  AppConfig,
  ExecutionMode,
  PackSummary,
  ReleaseNote,
  TabId,
  ThemeChoice,
} from "./types";

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [releases, setReleases] = useState<ReleaseNote[]>([]);
  const [activeTab, setActiveTab] = useState<TabId>("workbench");
  const [mode, setMode] = useState<ExecutionMode>("replay");
  const [theme, setTheme] = useState<ThemeChoice>("light");
  const [selectedPackId, setSelectedPackId] = useState("auto_fnol_claims");
  const [selectedCaseId, setSelectedCaseId] = useState("fnol_c02");
  const [selectedUploadId, setSelectedUploadId] = useState("");
  const [synthesisModel, setSynthesisModel] = useState("gemini-4-hydrogen");
  const [sftRefreshToken, setSftRefreshToken] = useState(0);
  const [loadError, setLoadError] = useState("");

  async function loadBootstrap() {
    try {
      const [cfg, pk, rel] = await Promise.all([fetchConfig(), fetchPacks(), fetchReleases()]);
      setConfig(cfg);
      setPacks(pk);
      setReleases(rel);
      setMode(cfg.default_mode);
      setSynthesisModel(cfg.default_synthesis_model);
      if (pk.length > 0 && !pk.some((p) => p.pack_id === selectedPackId)) {
        setSelectedPackId(pk[0].pack_id);
        setSelectedCaseId(pk[0].cases[0]?.case_id ?? "");
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Failed to connect to backend API");
    }
  }

  useEffect(() => {
    void loadBootstrap();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") {
      const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      root.setAttribute("data-theme", prefersDark ? "dark" : "light");
    } else {
      root.setAttribute("data-theme", theme);
    }
  }, [theme]);

  const tabs: Array<{ id: TabId; label: string; icon: ReactNode }> = [
    { id: "workbench", label: "Adjudication Workbench", icon: <FileSearch size={15} /> },
    { id: "sft", label: "Active-Learning SFT Factory", icon: <Sparkles size={15} /> },
    { id: "compare", label: "AI Comparison", icon: <GitCompare size={15} /> },
    { id: "ingest", label: "BYO Packets & Policies", icon: <FileUp size={15} /> },
    { id: "roi", label: "ROI & Benchmarks", icon: <BarChart3 size={15} /> },
    { id: "releases", label: "Releases", icon: <History size={15} /> },
  ];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-mark">PA</div>
          <div>
            <h1 className="brand-title">Multimodal Packet, Claim &amp; Policy Adjudicator</h1>
            <p className="brand-subtitle">
              Google ADK 2.16 · Gemini 4 Vision · Document AI Layout · BigQuery Hybrid RRF · Cloud DLP · Model Armor · Vertex AI SFT
            </p>
          </div>
        </div>

        <div className="topbar-controls">
          <span className="badge badge-sage">v{config?.version ?? "0.4.0"}</span>
          <div className="segmented" role="group" aria-label="Execution Mode">
            <button
              type="button"
              className={`seg-btn${mode === "replay" ? " active" : ""}`}
              onClick={() => setMode("replay")}
            >
              Replay
            </button>
            <button
              type="button"
              className={`seg-btn${mode === "live" ? " active" : ""}`}
              disabled={!config?.live_capable}
              title={config?.live_capable ? "Execute live on Vertex AI & BigQuery" : "Configure GCP_PROJECT_ID for live execution"}
              onClick={() => setMode("live")}
            >
              Live GCP
            </button>
          </div>

          <div className="segmented" role="group" aria-label="Theme">
            <button
              type="button"
              className={`seg-btn${theme === "light" ? " active" : ""}`}
              onClick={() => setTheme("light")}
              aria-label="Light theme"
            >
              <Sun size={13} />
            </button>
            <button
              type="button"
              className={`seg-btn${theme === "dark" ? " active" : ""}`}
              onClick={() => setTheme("dark")}
              aria-label="Dark theme"
            >
              <Moon size={13} />
            </button>
            <button
              type="button"
              className={`seg-btn${theme === "system" ? " active" : ""}`}
              onClick={() => setTheme("system")}
              aria-label="System theme"
            >
              <Monitor size={13} />
            </button>
          </div>
        </div>
      </header>

      <nav className="tab-bar" aria-label="Workspace navigation">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`tab-btn${activeTab === t.id ? " active" : ""}`}
            onClick={() => setActiveTab(t.id)}
          >
            {t.icon}
            {t.label}
          </button>
        ))}
      </nav>

      <main className="workspace-main">
        {loadError && <div className="error-banner">{loadError}</div>}

        <section className={activeTab === "workbench" ? "" : "tab-pane-hidden"}>
          <WorkbenchTab
            packs={packs}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            selectedCaseId={selectedCaseId}
            onSelectCase={setSelectedCaseId}
            selectedUploadId={selectedUploadId}
            onClearUploadId={() => setSelectedUploadId("")}
            mode={mode}
            models={config?.models ?? []}
            synthesisModel={synthesisModel}
            onSelectSynthesisModel={setSynthesisModel}
            onGoldenAdded={() => setSftRefreshToken((n) => n + 1)}
          />
        </section>

        <section className={activeTab === "sft" ? "" : "tab-pane-hidden"}>
          <SFTFactoryTab
            packs={packs}
            selectedPackId={selectedPackId}
            active={activeTab === "sft"}
            refreshToken={sftRefreshToken}
            onOpenCaseInWorkbench={(pid, cid) => {
              setSelectedUploadId("");
              setSelectedPackId(pid);
              setSelectedCaseId(cid);
              setActiveTab("workbench");
            }}
          />
        </section>

        <section className={activeTab === "compare" ? "" : "tab-pane-hidden"}>
          <CompareTab
            packs={packs}
            selectedPackId={selectedPackId}
            selectedCaseId={selectedCaseId}
            mode={mode}
            models={config?.models ?? []}
            synthesisModel={synthesisModel}
            onSelectSynthesisModel={setSynthesisModel}
          />
        </section>

        <section className={activeTab === "ingest" ? "" : "tab-pane-hidden"}>
          <IngestTab
            packs={packs}
            selectedPackId={selectedPackId}
            onPacksChanged={() => void fetchPacks().then(setPacks)}
            onOpenUploadedPacket={(pid, uploadId) => {
              setSelectedPackId(pid);
              setSelectedUploadId(uploadId);
              setActiveTab("workbench");
            }}
          />
        </section>

        <section className={activeTab === "roi" ? "" : "tab-pane-hidden"}>
          <ROIBenchmarksTab
            models={config?.models ?? []}
            tcoModelIds={config?.tco_model_ids ?? []}
          />
        </section>

        <section className={activeTab === "releases" ? "" : "tab-pane-hidden"}>
          <ReleasesTab releases={releases} />
        </section>
      </main>
    </div>
  );
}
