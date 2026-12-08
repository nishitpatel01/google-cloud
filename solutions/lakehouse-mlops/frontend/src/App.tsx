import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, useLocation } from "react-router-dom";
import { fetchMeta, fetchPacks } from "./api/client";
import { Shell, type ActiveJobsMap } from "./components/Shell";
import { AnalystPage } from "./pages/AnalystPage";
import { BenchmarkPage } from "./pages/BenchmarkPage";
import { ComparePage } from "./pages/ComparePage";
import { IngestPage } from "./pages/IngestPage";
import { MLOpsPage } from "./pages/MLOpsPage";
import { ReleasesPage } from "./pages/ReleasesPage";
import type {
  ExecutionMode,
  MetaResponse,
  PackSummary,
  ThemePreference,
} from "./types/lakehouse";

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
  const [activePackId, setActivePackId] = useState<string>("retail_margin_demand");
  const [mode, setMode] = useState<ExecutionMode>("replay");
  const [synthesisModel, setSynthesisModel] = useState<string>("gemini-4-hydrogen");
  const [theme, setTheme] = useState<ThemePreference>("system");
  const [activeJobs, setActiveJobs] = useState<ActiveJobsMap>({
    analyst: false,
    compare: false,
    mlops: false,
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
        // Keep safe defaults during initial mount
      });
  }, []);

  const activePack = useMemo(
    () => packs.find((p) => p.pack_id === activePackId) ?? packs[0] ?? null,
    [packs, activePackId]
  );

  const setAnalystRunning = useCallback((running: boolean) => {
    setActiveJobs((prev) => ({ ...prev, analyst: running }));
  }, []);

  const setCompareRunning = useCallback((running: boolean) => {
    setActiveJobs((prev) => ({ ...prev, compare: running }));
  }, []);

  const setMLOpsRunning = useCallback((running: boolean) => {
    setActiveJobs((prev) => ({ ...prev, mlops: running }));
  }, []);

  const path = location.pathname;
  const isMLOps = path.startsWith("/mlops");
  const isCompare = path.startsWith("/compare");
  const isIngest = path.startsWith("/ingest");
  const isBenchmark = path.startsWith("/benchmark");
  const isReleases = path.startsWith("/releases");
  const isAnalyst = !isMLOps && !isCompare && !isIngest && !isBenchmark && !isReleases;

  return (
    <Shell
      meta={meta}
      packs={packs}
      activePackId={activePackId}
      onChangePack={setActivePackId}
      synthesisModel={synthesisModel}
      onChangeModel={setSynthesisModel}
      mode={mode}
      onChangeMode={setMode}
      theme={theme}
      onChangeTheme={setTheme}
      activeJobs={activeJobs}
    >
      {/* Keep every tab mounted so switching views never cancels active SSE streams or state */}
      <div className={isAnalyst ? undefined : "tab-pane-hidden"}>
        <AnalystPage
          meta={meta}
          pack={activePack}
          mode={mode}
          synthesisModel={synthesisModel}
          onRunningChange={setAnalystRunning}
        />
      </div>
      <div className={isMLOps ? undefined : "tab-pane-hidden"}>
        <MLOpsPage
          mode={mode}
          synthesisModel={synthesisModel}
          onRunningChange={setMLOpsRunning}
        />
      </div>
      <div className={isCompare ? undefined : "tab-pane-hidden"}>
        <ComparePage
          meta={meta}
          pack={activePack}
          mode={mode}
          synthesisModel={synthesisModel}
          onRunningChange={setCompareRunning}
        />
      </div>
      <div className={isIngest ? undefined : "tab-pane-hidden"}>
        <IngestPage pack={activePack} mode={mode} />
      </div>
      <div className={isBenchmark ? undefined : "tab-pane-hidden"}>
        <BenchmarkPage meta={meta} pack={activePack} synthesisModel={synthesisModel} />
      </div>
      <div className={isReleases ? undefined : "tab-pane-hidden"}>
        <ReleasesPage />
      </div>
    </Shell>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <WorkspaceApp />
    </BrowserRouter>
  );
}
