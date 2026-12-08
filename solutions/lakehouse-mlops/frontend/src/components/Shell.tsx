import {
  Activity,
  BarChart3,
  Database,
  GitCompareArrows,
  History,
  Monitor,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
  Upload,
} from "lucide-react";
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import type {
  ExecutionMode,
  MetaResponse,
  PackSummary,
  ThemePreference,
} from "../types/lakehouse";

export interface ActiveJobsMap {
  analyst: boolean;
  compare: boolean;
  mlops: boolean;
}

interface ShellProps {
  meta: MetaResponse | null;
  packs: PackSummary[];
  activePackId: string;
  onChangePack: (packId: string) => void;
  synthesisModel: string;
  onChangeModel: (modelId: string) => void;
  mode: ExecutionMode;
  onChangeMode: (mode: ExecutionMode) => void;
  theme: ThemePreference;
  onChangeTheme: (theme: ThemePreference) => void;
  activeJobs: ActiveJobsMap;
  children: ReactNode;
}

export function Shell({
  meta,
  packs,
  activePackId,
  onChangePack,
  synthesisModel,
  onChangeModel,
  mode,
  onChangeMode,
  theme,
  onChangeTheme,
  activeJobs,
  children,
}: ShellProps) {
  const location = useLocation();
  const path = location.pathname;
  const synthesisModels = (meta?.models ?? []).filter((m) => m.supports_synthesis);
  const liveAllowed = Boolean(meta?.live_capable);

  const navItems = [
    { to: "/", label: "Lakehouse Analyst", icon: Sparkles, active: path === "/", running: activeJobs.analyst },
    { to: "/mlops", label: "Risk & Drift CT", icon: Activity, active: path.startsWith("/mlops"), running: activeJobs.mlops },
    { to: "/compare", label: "AI Comparison", icon: GitCompareArrows, active: path.startsWith("/compare"), running: activeJobs.compare },
    { to: "/ingest", label: "BYO Data & Metrics", icon: Upload, active: path.startsWith("/ingest"), running: false },
    { to: "/benchmark", label: "ROI & Benchmarks", icon: BarChart3, active: path.startsWith("/benchmark"), running: false },
    { to: "/releases", label: "Releases", icon: History, active: path.startsWith("/releases"), running: false },
  ];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark" aria-hidden="true">
              <Database size={18} />
            </div>
            <div>
              <div className="brand-title">Agentic Lakehouse, BI &amp; MLOps CT</div>
              <div className="brand-sub">
                Self-correcting ADK LoopAgent · BigLake Parquet · BQML Shapley &amp; Fairness CT
              </div>
            </div>
          </div>

          <nav className="nav-tabs" aria-label="Workspace navigation">
            {navItems.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  className={`nav-tab ${item.active ? "active" : ""}`}
                >
                  <Icon size={14} aria-hidden="true" />
                  <span>{item.label}</span>
                  {item.running && <span className="tab-running-dot" title="Active stream" />}
                </Link>
              );
            })}
          </nav>

          <div className="header-controls">
            <label className="sr-only" htmlFor="pack-select">
              Industry Pack
            </label>
            <select
              id="pack-select"
              aria-label="Select industry lakehouse pack"
              className="select-control"
              value={activePackId}
              onChange={(e) => onChangePack(e.target.value)}
            >
              {packs.map((p) => (
                <option key={p.pack_id} value={p.pack_id}>
                  {p.title}
                </option>
              ))}
            </select>

            <label className="sr-only" htmlFor="model-select">
              AI Synthesis Model
            </label>
            <select
              id="model-select"
              aria-label="Select AI synthesis model"
              className="select-control"
              value={synthesisModel}
              onChange={(e) => onChangeModel(e.target.value)}
            >
              {synthesisModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>

            <div className="segmented-group" role="group" aria-label="Execution mode">
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={mode === "live"}
                disabled={!liveAllowed}
                title={
                  liveAllowed
                    ? "Run live ADK LoopAgent against BigQuery, BigLake Parquet & BQML"
                    : "Configure GCP_PROJECT_ID to enable Live Cloud mode"
                }
                onClick={() => onChangeMode("live")}
              >
                Live Cloud
              </button>
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={mode === "replay"}
                title="Replay verified recorded benchmarks with zero cloud charges"
                onClick={() => onChangeMode("replay")}
              >
                Replay
              </button>
            </div>

            <div className="segmented-group" role="group" aria-label="Color theme">
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={theme === "system"}
                onClick={() => onChangeTheme("system")}
              >
                <Monitor size={13} aria-hidden="true" />
                System
              </button>
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={theme === "light"}
                onClick={() => onChangeTheme("light")}
              >
                <Sun size={13} aria-hidden="true" />
                Light
              </button>
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={theme === "dark"}
                onClick={() => onChangeTheme("dark")}
              >
                <Moon size={13} aria-hidden="true" />
                Dark
              </button>
            </div>

            <span className={`badge ${meta?.model_armor_configured ? "badge-verified" : ""}`}>
              <ShieldCheck size={12} aria-hidden="true" />
              {meta?.model_armor_configured ? "Model Armor Active" : "Read-Only + Byte Cap"}
            </span>
          </div>
        </div>
      </header>

      <main className="main-content">{children}</main>

      <footer className="footer">
        <span>
          Self-Correcting Agentic Lakehouse, BI &amp; MLOps CT · v{meta?.version ?? "0.4.0"}
        </span>
        <span>
          Google ADK 2.16 LoopAgent · BigQuery + BigLake Parquet · BQML Shapley · Gemini 4 &amp; Claude Opus 5.5
        </span>
      </footer>
    </div>
  );
}
