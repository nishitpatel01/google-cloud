import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, useLocation } from "react-router-dom";
import { fetchMeta, fetchPacks } from "./api/client";
import { Shell, type ActiveJobsMap } from "./components/Shell";
import { BenchmarkPage } from "./pages/BenchmarkPage";
import { ComparePage } from "./pages/ComparePage";
import { IngestPage } from "./pages/IngestPage";
import { ReleasesPage } from "./pages/ReleasesPage";
import { WarRoomPage } from "./pages/WarRoomPage";
import type { MetaResponse, PackSummary, ThemePreference } from "./types/warroom";

function resolveTheme(pref: ThemePreference): "light" | "dark" {
  if (pref === "light" || pref === "dark") return pref;
  if (typeof window !== "undefined" && window.matchMedia) {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return "light";
}

function WorkspaceApp() {
  const location = useLocation();
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [activePackId, setActivePackId] = useState<string>("secops_siem_triage");
  const [mode, setMode] = useState<"replay" | "live">("replay");
  const [synthesisModel, setSynthesisModel] = useState<string>("gemini-4-hydrogen");
  const [theme, setTheme] = useState<ThemePreference>("system");
  const [activeJobs, setActiveJobs] = useState<ActiveJobsMap>({
    warroom: false,
    compare: false,
    ingest: false,
  });

  useEffect(() => {
    const apply = () => {
      document.documentElement.setAttribute("data-theme", resolveTheme(theme));
    };
    apply();
    if (theme !== "system" || !window.matchMedia) return;
    const mql = window.matchMedia("(prefers-color-scheme: dark)");
    const listener = () => apply();
    mql.addEventListener("change", listener);
    return () => mql.removeEventListener("change", listener);
  }, [theme]);

  useEffect(() => {
    Promise.all([fetchMeta(), fetchPacks()])
      .then(([m, p]) => {
        setMeta(m);
        setPacks(p);
        setMode(m.default_mode);
        if (m.default_synthesis_model) {
          setSynthesisModel(m.default_synthesis_model);
        }
        if (p.length > 0) {
          setActivePackId((curr) => (p.some((x) => x.pack_id === curr) ? curr : p[0].pack_id));
        }
      })
      .catch(() => {
        // Keep defaults if backend unavailable during initial mount
      });
  }, []);

  const activePack = useMemo(
    () => packs.find((p) => p.pack_id === activePackId) ?? packs[0] ?? null,
    [packs, activePackId]
  );

  const setWarRoomRunning = useCallback((running: boolean) => {
    setActiveJobs((prev) => ({ ...prev, warroom: running }));
  }, []);

  const setCompareRunning = useCallback((running: boolean) => {
    setActiveJobs((prev) => ({ ...prev, compare: running }));
  }, []);

  const setIngestRunning = useCallback((running: boolean) => {
    setActiveJobs((prev) => ({ ...prev, ingest: running }));
  }, []);

  const path = location.pathname;
  const isCompare = path.startsWith("/compare");
  const isIngest = path.startsWith("/ingest");
  const isBenchmark = path.startsWith("/benchmark");
  const isReleases = path.startsWith("/releases");
  const isWarRoom = !isCompare && !isIngest && !isBenchmark && !isReleases;

  return (
    <Shell
      meta={meta}
      packs={packs}
      activePackId={activePackId}
      onSelectPack={setActivePackId}
      mode={mode}
      onChangeMode={setMode}
      synthesisModel={synthesisModel}
      onChangeModel={setSynthesisModel}
      theme={theme}
      onChangeTheme={setTheme}
      activeJobs={activeJobs}
    >
      <div className={isWarRoom ? "" : "tab-pane-hidden"} aria-hidden={!isWarRoom}>
        <WarRoomPage
          meta={meta}
          pack={activePack}
          mode={mode}
          synthesisModel={synthesisModel}
          onRunningChange={setWarRoomRunning}
        />
      </div>
      <div className={isCompare ? "" : "tab-pane-hidden"} aria-hidden={!isCompare}>
        <ComparePage
          meta={meta}
          pack={activePack}
          mode={mode}
          synthesisModel={synthesisModel}
          onRunningChange={setCompareRunning}
        />
      </div>
      <div className={isIngest ? "" : "tab-pane-hidden"} aria-hidden={!isIngest}>
        <IngestPage pack={activePack} mode={mode} onRunningChange={setIngestRunning} />
      </div>
      <div className={isBenchmark ? "" : "tab-pane-hidden"} aria-hidden={!isBenchmark}>
        <BenchmarkPage meta={meta} pack={activePack} synthesisModel={synthesisModel} />
      </div>
      <div className={isReleases ? "" : "tab-pane-hidden"} aria-hidden={!isReleases}>
        <ReleasesPage />
      </div>
    </Shell>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <WorkspaceApp />
    </BrowserRouter>
  );
}
