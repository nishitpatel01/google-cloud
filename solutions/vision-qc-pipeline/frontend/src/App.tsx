import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  BarChart3,
  ClipboardList,
  FileUp,
  GitCompare,
  History,
  Monitor,
  Moon,
  ScanEye,
  Sun,
} from "lucide-react";
import {
  fetchCapaRecords,
  fetchCapaRuns,
  fetchConfig,
  fetchPackDetail,
  fetchPacks,
  fetchReleases,
} from "./api";
import { CompareTab } from "./components/CompareTab";
import { IngestTab } from "./components/IngestTab";
import { NCRLedgerTab } from "./components/NCRLedgerTab";
import { QCWorkbenchTab } from "./components/QCWorkbenchTab";
import { ReleasesTab } from "./components/ReleasesTab";
import { ROIBenchmarksTab } from "./components/ROIBenchmarksTab";
import { SPCParetoTab } from "./components/SPCParetoTab";
import type {
  CAPARecord,
  DemoMode,
  PackSummary,
  QCPackDefinition,
  QCRunSummary,
  ReleasesPayload,
  RuntimeConfig,
  TabId,
  ThemeMode,
} from "./types";

const TABS: Array<{ id: TabId; label: string; icon: typeof ScanEye }> = [
  { id: "workbench", label: "QC Workbench", icon: ScanEye },
  { id: "spc", label: "SPC & Pareto", icon: Activity },
  { id: "compare", label: "AI Comparison", icon: GitCompare },
  { id: "ledger", label: "NCR Ledger", icon: ClipboardList },
  { id: "ingest", label: "BYO Data", icon: FileUp },
  { id: "roi-benchmarks", label: "ROI & Benchmarks", icon: BarChart3 },
  { id: "releases", label: "Releases", icon: History },
];

export default function App() {
  const [config, setConfig] = useState<RuntimeConfig | null>(null);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [selectedPackId, setSelectedPackId] = useState<string>("");
  const [packCache, setPackCache] = useState<Record<string, QCPackDefinition>>({});
  const [releases, setReleases] = useState<ReleasesPayload | null>(null);
  const [runs, setRuns] = useState<QCRunSummary[]>([]);
  const [records, setRecords] = useState<CAPARecord[]>([]);
  const [requestedScenarioId, setRequestedScenarioId] = useState<string>("");

  const [mode, setMode] = useState<DemoMode>("replay");
  const [theme, setTheme] = useState<ThemeMode>("light");
  const [activeTab, setActiveTab] = useState<TabId>("workbench");
  const [bootError, setBootError] = useState<string>("");

  // Theme applied strictly via data-theme attribute (zero inline styles, zero web storage)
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
      const [r, rec] = await Promise.all([fetchCapaRuns(), fetchCapaRecords()]);
      setRuns(r);
      setRecords(rec);
    } catch {
      // keep existing ledger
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
        setMode(cfg.demo_mode === "live" && cfg.live_capable ? "live" : "replay");
        setPacks(packList);
        setReleases(rel);
        const preferred =
          packList.find((p) => p.pack_id === "pcb_electronics_qc")?.pack_id ??
          packList[0]?.pack_id ??
          "";
        setSelectedPackId(preferred);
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
    void reloadActivePack(selectedPackId);
  }, [selectedPackId, packCache, reloadActivePack]);

  const activePack = selectedPackId ? packCache[selectedPackId] ?? null : null;

  const synthesisModels = useMemo(
    () => (config?.models ?? []).filter((m) => m.supports_synthesis),
    [config]
  );
  const judgeModels = useMemo(
    () => (config?.models ?? []).filter((m) => m.supports_judge),
    [config]
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-mark">
            <ScanEye size={22} />
          </div>
          <div>
            <h1 className="brand-title">Vision QC Studio</h1>
            <p className="brand-subtitle">
              Automated Visual Defect QC &amp; Retail Shelf Analytics · Gemini 4 &amp; Cloud Vision v1 ·{" "}
              {config ? `v${config.version}` : "loading…"}
            </p>
          </div>
        </div>

        <div className="topbar-controls">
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
              title={config?.live_capable ? "Run against live Vertex AI & Cloud Vision" : "Live GCP disabled"}
              onClick={() => setMode("live")}
            >
              Live GCP
            </button>
          </div>

          <div className="segmented" role="group" aria-label="Color Theme">
            <button
              type="button"
              className={`seg-btn${theme === "light" ? " active" : ""}`}
              aria-label="Light theme"
              onClick={() => setTheme("light")}
            >
              <Sun size={13} />
            </button>
            <button
              type="button"
              className={`seg-btn${theme === "dark" ? " active" : ""}`}
              aria-label="Dark theme"
              onClick={() => setTheme("dark")}
            >
              <Moon size={13} />
            </button>
            <button
              type="button"
              className={`seg-btn${theme === "system" ? " active" : ""}`}
              aria-label="System theme"
              onClick={() => setTheme("system")}
            >
              <Monitor size={13} />
            </button>
          </div>
        </div>
      </header>

      <nav className="tab-nav" aria-label="Studio Sections">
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
            </button>
          );
        })}
      </nav>

      <main className="main-content">
        {bootError && <div className="notice-box notice-error">{bootError}</div>}

        <div className={activeTab === "workbench" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <QCWorkbenchTab
            packs={packs}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            pack={activePack}
            mode={mode}
            synthesisModels={synthesisModels}
            defaultModel={config?.default_synthesis_model ?? "gemini-4-hydrogen"}
            requestedScenarioId={requestedScenarioId}
            onScenarioConsumed={() => setRequestedScenarioId("")}
            onLedgerChanged={refreshLedger}
          />
        </div>

        <div className={activeTab === "spc" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <SPCParetoTab
            packs={packs}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            mode={mode}
          />
        </div>

        <div className={activeTab === "compare" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <CompareTab
            packs={packs}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            pack={activePack}
            mode={mode}
            synthesisModels={synthesisModels}
            judgeModels={judgeModels}
            defaultModel={config?.default_synthesis_model ?? "gemini-4-hydrogen"}
          />
        </div>

        <div className={activeTab === "ledger" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <NCRLedgerTab
            packs={packs}
            runs={runs}
            records={records}
            onRefresh={refreshLedger}
          />
        </div>

        <div className={activeTab === "ingest" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <IngestTab
            packs={packs}
            selectedPackId={selectedPackId}
            onSelectPack={setSelectedPackId}
            mode={mode}
            onPackUpdated={reloadActivePack}
            onOpenScenario={(sid) => {
              setRequestedScenarioId(sid);
              setActiveTab("workbench");
            }}
          />
        </div>

        <div className={activeTab === "roi-benchmarks" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <ROIBenchmarksTab
            tcoModelIds={config?.tco_model_ids ?? []}
            defaultModel={config?.default_synthesis_model ?? "gemini-4-hydrogen"}
          />
        </div>

        <div className={activeTab === "releases" ? "tab-pane" : "tab-pane tab-pane-hidden"}>
          <ReleasesTab releases={releases} />
        </div>
      </main>
    </div>
  );
}
