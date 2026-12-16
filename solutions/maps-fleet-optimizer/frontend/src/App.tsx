import { useCallback, useEffect, useState } from "react";
import {
  BarChart3,
  ClipboardList,
  FileUp,
  GitCompare,
  History,
  MapPin,
  Monitor,
  Moon,
  ShieldCheck,
  Sun,
} from "lucide-react";
import {
  fetchConfig,
  fetchDispatchRecords,
  fetchDispatchRuns,
  fetchPackDetail,
  fetchPacks,
  fetchReleases,
} from "./api";
import { CompareTab } from "./components/CompareTab";
import { DispatchLedgerTab } from "./components/DispatchLedgerTab";
import { DispatchStudioTab } from "./components/DispatchStudioTab";
import { IngestTab } from "./components/IngestTab";
import { ReleasesTab } from "./components/ReleasesTab";
import { ROIBenchmarksTab } from "./components/ROIBenchmarksTab";
import type {
  DemoMode,
  DispatchPublishRecord,
  DispatchRunSummary,
  FleetPackDefinition,
  PackSummary,
  ReleasesPayload,
  RuntimeConfig,
  TabId,
  ThemeMode,
} from "./types";

const TABS: Array<{ id: TabId; label: string; icon: typeof MapPin }> = [
  { id: "studio", label: "Dispatch Studio", icon: MapPin },
  { id: "compare", label: "AI Comparison", icon: GitCompare },
  { id: "ledger", label: "Dispatch Ledger", icon: ClipboardList },
  { id: "ingest", label: "BYO Fleet & Stops", icon: FileUp },
  { id: "roi-benchmarks", label: "ROI & Benchmarks", icon: BarChart3 },
  { id: "releases", label: "Releases", icon: History },
];

export default function App() {
  const [config, setConfig] = useState<RuntimeConfig | null>(null);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [selectedPackId, setSelectedPackId] = useState<string>("");
  const [packCache, setPackCache] = useState<Record<string, FleetPackDefinition>>({});
  const [releases, setReleases] = useState<ReleasesPayload | null>(null);
  const [runs, setRuns] = useState<DispatchRunSummary[]>([]);
  const [records, setRecords] = useState<DispatchPublishRecord[]>([]);

  const [mode, setMode] = useState<DemoMode>("replay");
  const [theme, setTheme] = useState<ThemeMode>("light");
  const [activeTab, setActiveTab] = useState<TabId>("studio");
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

  const refreshLedger = useCallback(async () => {
    try {
      const [r, rec] = await Promise.all([fetchDispatchRuns(), fetchDispatchRecords()]);
      setRuns(r);
      setRecords(rec);
    } catch {
      // keep existing ledger on transient errors
    }
  }, []);

  const reloadActivePack = useCallback(async (packId: string) => {
    if (!packId) return;
    try {
      const [detail, packList] = await Promise.all([fetchPackDetail(packId), fetchPacks()]);
      setPackCache((prev) => ({ ...prev, [packId]: detail }));
      setPacks(packList);
    } catch (err) {
      setBootError(err instanceof Error ? err.message : String(err));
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
          packList.find((p) => p.pack_id === "home_health_austin")?.pack_id ||
          packList[0]?.pack_id ||
          "";
        setSelectedPackId(defaultPack);
        await refreshLedger();
      } catch (err) {
        if (active) setBootError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [refreshLedger]);

  useEffect(() => {
    if (!selectedPackId || packCache[selectedPackId]) return;
    let active = true;
    (async () => {
      try {
        const detail = await fetchPackDetail(selectedPackId);
        if (active) {
          setPackCache((prev) => ({ ...prev, [selectedPackId]: detail }));
        }
      } catch (err) {
        if (active) setBootError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [selectedPackId, packCache]);

  const activePack = selectedPackId ? (packCache[selectedPackId] ?? null) : null;

  if (bootError) {
    return (
      <div className="app-shell">
        <main className="main-content">
          <div className="notice-box notice-error">
            Unable to connect to the Grounded Fleet Optimizer backend: {bootError}
          </div>
        </main>
      </div>
    );
  }

  if (!config) {
    return (
      <div className="app-shell">
        <main className="main-content">
          <div className="card">Loading Grounded Fleet, Home-Health &amp; Field-Visit Optimizer…</div>
        </main>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-mark" aria-hidden="true">
            <MapPin size={22} />
          </div>
          <div>
            <h1 className="brand-title">Grounded Fleet, Home-Health &amp; Field-Visit Optimizer</h1>
            <p className="brand-subtitle">
              Vertex AI Gemini 4 · Google Maps Platform · Google ADK 2.16 · BigQuery Hybrid RRF · Deterministic Constraint Solver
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
              title={
                config.live_capable
                  ? "Execute live on Vertex AI & Google Maps Platform"
                  : "Configure GCP_PROJECT_ID on backend to enable Live mode"
              }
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
              {t.id === "ledger" && runs.length > 0 && <span className="pill">{runs.length}</span>}
            </button>
          );
        })}
      </nav>

      {/* Keep all 6 tabs mounted with .tab-pane-hidden so switching tabs never cancels SSE or resets work */}
      <main className="main-content">
        <section className={activeTab === "studio" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <DispatchStudioTab
            config={config}
            mode={mode}
            packs={packs}
            activePack={activePack}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            onLedgerChanged={() => void refreshLedger()}
          />
        </section>
        <section className={activeTab === "compare" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <CompareTab
            config={config}
            mode={mode}
            packs={packs}
            activePack={activePack}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
          />
        </section>
        <section className={activeTab === "ledger" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <DispatchLedgerTab
            packs={packs}
            runs={runs}
            records={records}
            onRefresh={() => void refreshLedger()}
          />
        </section>
        <section className={activeTab === "ingest" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <IngestTab
            mode={mode}
            packs={packs}
            selectedPackId={selectedPackId}
            onPackUpdated={() => void reloadActivePack(selectedPackId)}
          />
        </section>
        <section className={activeTab === "roi-benchmarks" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <ROIBenchmarksTab config={config} />
        </section>
        <section className={activeTab === "releases" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <ReleasesTab releases={releases} />
        </section>
      </main>
    </div>
  );
}
