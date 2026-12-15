import { useCallback, useEffect, useState } from "react";
import {
  BarChart3,
  ClipboardList,
  FileUp,
  GitCompare,
  HardHat,
  History,
  Monitor,
  Moon,
  Radio,
  ShieldCheck,
  Sun,
} from "lucide-react";
import {
  fetchConfig,
  fetchIncidents,
  fetchPackDetail,
  fetchPacks,
  fetchReleases,
  fetchSignoffs,
} from "./api";
import { CompareTab } from "./components/CompareTab";
import { FieldHudTab } from "./components/FieldHudTab";
import { IncidentLedgerTab } from "./components/IncidentLedgerTab";
import { IngestTab } from "./components/IngestTab";
import { ReleasesTab } from "./components/ReleasesTab";
import { ROIBenchmarksTab } from "./components/ROIBenchmarksTab";
import type {
  DemoMode,
  FieldPackDefinition,
  PackSummary,
  ReleasesPayload,
  RuntimeConfig,
  SafetyIncidentRecord,
  TabId,
  ThemeMode,
  WorkOrderSignOffRecord,
} from "./types";

const TABS: Array<{ id: TabId; label: string; icon: typeof Radio }> = [
  { id: "field-hud", label: "Field HUD", icon: Radio },
  { id: "compare", label: "AI Comparison", icon: GitCompare },
  { id: "incidents", label: "EHS Incident Ledger", icon: ClipboardList },
  { id: "ingest", label: "BYO Manuals", icon: FileUp },
  { id: "roi-benchmarks", label: "ROI & Benchmarks", icon: BarChart3 },
  { id: "releases", label: "Releases", icon: History },
];

export default function App() {
  const [config, setConfig] = useState<RuntimeConfig | null>(null);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [selectedPackId, setSelectedPackId] = useState<string>("");
  const [activePack, setActivePack] = useState<FieldPackDefinition | null>(null);
  const [releases, setReleases] = useState<ReleasesPayload | null>(null);
  const [incidents, setIncidents] = useState<SafetyIncidentRecord[]>([]);
  const [signoffs, setSignoffs] = useState<WorkOrderSignOffRecord[]>([]);

  const [mode, setMode] = useState<DemoMode>("replay");
  const [theme, setTheme] = useState<ThemeMode>("light");
  const [activeTab, setActiveTab] = useState<TabId>("field-hud");
  const [bootError, setBootError] = useState<string>("");

  // Apply theme strictly via data-theme attribute (zero inline styles, zero web storage)
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const resolved = theme === "system" ? (mq.matches ? "dark" : "light") : theme;
      document.documentElement.setAttribute("data-theme", resolved);
    };
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [theme]);

  const refreshEhsLedger = useCallback(async () => {
    try {
      const [inc, so] = await Promise.all([fetchIncidents(), fetchSignoffs()]);
      setIncidents(inc);
      setSignoffs(so);
    } catch {
      // keep existing ledger on transient errors
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [cfg, packList, rel] = await Promise.all([
          fetchConfig(),
          fetchPacks(),
          fetchReleases(),
        ]);
        if (!active) return;
        setConfig(cfg);
        setMode(cfg.demo_mode);
        setPacks(packList);
        setReleases(rel);
        const defaultPack =
          packList.find((p) => p.pack_id === "electrical_loto_panel")?.pack_id ||
          packList[0]?.pack_id ||
          "";
        setSelectedPackId(defaultPack);
        await refreshEhsLedger();
      } catch (err) {
        if (active) setBootError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [refreshEhsLedger]);

  useEffect(() => {
    if (!selectedPackId) return;
    let active = true;
    (async () => {
      try {
        const detail = await fetchPackDetail(selectedPackId);
        if (active) setActivePack(detail);
      } catch (err) {
        if (active) setBootError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [selectedPackId]);

  if (bootError) {
    return (
      <div className="app-shell">
        <main className="main-content">
          <div className="notice-box notice-error">
            Unable to connect to the Live Field Copilot backend: {bootError}
          </div>
        </main>
      </div>
    );
  }

  if (!config) {
    return (
      <div className="app-shell">
        <main className="main-content">
          <div className="card">Loading Live Field-Technician Visual Copilot &amp; Safety Guardian…</div>
        </main>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-mark" aria-hidden="true">
            <HardHat size={22} />
          </div>
          <div>
            <h1 className="brand-title">Live Field-Technician Visual Copilot &amp; Safety Guardian</h1>
            <p className="brand-subtitle">
              Vertex AI Gemini Live API · Google ADK 2.16 · Gemini 4 Vision · BigQuery Hybrid RRF · Deterministic OSHA/EPA Safety Interlock
            </p>
          </div>
        </div>

        <div className="topbar-controls">
          <span className={config.model_armor_configured ? "pill pill-sage" : "pill pill-slate"}>
            <ShieldCheck size={12} />
            Model Armor: {config.model_armor_configured ? "Active" : "Optional"}
          </span>

          <div className="segmented" role="group" aria-label="Execution mode">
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
              disabled={!config.live_capable}
              title={config.live_capable ? "Execute live on Vertex AI" : "Configure GCP_PROJECT_ID on backend to enable Live mode"}
              onClick={() => setMode("live")}
            >
              Live
            </button>
          </div>

          <div className="segmented" role="group" aria-label="Color theme">
            <button
              type="button"
              className={`seg-btn${theme === "light" ? " active" : ""}`}
              onClick={() => setTheme("light")}
              aria-label="Light theme"
            >
              <Sun size={12} /> Light
            </button>
            <button
              type="button"
              className={`seg-btn${theme === "dark" ? " active" : ""}`}
              onClick={() => setTheme("dark")}
              aria-label="Dark theme"
            >
              <Moon size={12} /> Dark
            </button>
            <button
              type="button"
              className={`seg-btn${theme === "system" ? " active" : ""}`}
              onClick={() => setTheme("system")}
              aria-label="System theme"
            >
              <Monitor size={12} /> System
            </button>
          </div>

          <span className="pill mono">v{config.version}</span>
        </div>
      </header>

      <nav className="tab-nav" aria-label="Primary navigation">
        {TABS.map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              type="button"
              className={`tab-btn${activeTab === t.id ? " active" : ""}`}
              onClick={() => setActiveTab(t.id)}
            >
              <Icon size={15} /> {t.label}
              {t.id === "incidents" && incidents.length > 0 && (
                <span className="pill">{incidents.length}</span>
              )}
            </button>
          );
        })}
      </nav>

      <main className="main-content">
        {activeTab === "field-hud" && (
          <FieldHudTab
            config={config}
            mode={mode}
            packs={packs}
            activePack={activePack}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            onIncidentOrSignoffChanged={() => void refreshEhsLedger()}
          />
        )}
        {activeTab === "compare" && (
          <CompareTab
            config={config}
            mode={mode}
            packs={packs}
            activePack={activePack}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
          />
        )}
        {activeTab === "incidents" && (
          <IncidentLedgerTab
            packs={packs}
            incidents={incidents}
            signoffs={signoffs}
            onRefresh={() => void refreshEhsLedger()}
          />
        )}
        {activeTab === "ingest" && (
          <IngestTab mode={mode} packs={packs} selectedPackId={selectedPackId} />
        )}
        {activeTab === "roi-benchmarks" && <ROIBenchmarksTab config={config} />}
        {activeTab === "releases" && <ReleasesTab releases={releases} />}
      </main>
    </div>
  );
}
