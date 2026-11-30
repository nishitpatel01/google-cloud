import {
  Activity,
  BarChart3,
  GitCompare,
  History,
  Monitor,
  Moon,
  ShieldAlert,
  ShieldCheck,
  Sun,
  Upload,
} from "lucide-react";
import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import type { MetaResponse, PackSummary, ThemePreference } from "../types/warroom";

export interface ActiveJobsMap {
  warroom: boolean;
  compare: boolean;
  ingest: boolean;
}

interface ShellProps {
  meta: MetaResponse | null;
  packs: PackSummary[];
  activePackId: string;
  onSelectPack: (packId: string) => void;
  mode: "replay" | "live";
  onChangeMode: (mode: "replay" | "live") => void;
  synthesisModel: string;
  onChangeModel: (modelId: string) => void;
  theme: ThemePreference;
  onChangeTheme: (theme: ThemePreference) => void;
  activeJobs: ActiveJobsMap;
  children: ReactNode;
}

export function Shell({
  meta,
  packs,
  activePackId,
  onSelectPack,
  mode,
  onChangeMode,
  synthesisModel,
  onChangeModel,
  theme,
  onChangeTheme,
  activeJobs,
  children,
}: ShellProps) {
  const liveAllowed = Boolean(meta?.live_capable);
  const models = (meta?.models ?? []).filter((m) => m.supports_synthesis);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              <ShieldAlert size={18} />
            </span>
            <div>
              <div className="brand-title">Operations &amp; Incident War Room</div>
              <div className="brand-sub">
                Parallel multi-agent triage, prompt-injection defense &amp; atomic Cloud Workflows sagas
              </div>
            </div>
          </div>

          <nav className="nav-tabs" aria-label="Primary workspace navigation">
            <NavLink to="/" end className={({ isActive }) => `nav-tab${isActive ? " active" : ""}`}>
              <Activity size={15} aria-hidden="true" />
              War Room
              {activeJobs.warroom && <span className="tab-running-dot" aria-label="Running" />}
            </NavLink>
            <NavLink to="/compare" className={({ isActive }) => `nav-tab${isActive ? " active" : ""}`}>
              <GitCompare size={15} aria-hidden="true" />
              AI Comparison
              {activeJobs.compare && <span className="tab-running-dot" aria-label="Running" />}
            </NavLink>
            <NavLink to="/ingest" className={({ isActive }) => `nav-tab${isActive ? " active" : ""}`}>
              <Upload size={15} aria-hidden="true" />
              BYO Logs &amp; MCP
              {activeJobs.ingest && <span className="tab-running-dot" aria-label="Running" />}
            </NavLink>
            <NavLink to="/benchmark" className={({ isActive }) => `nav-tab${isActive ? " active" : ""}`}>
              <BarChart3 size={15} aria-hidden="true" />
              ROI &amp; Benchmarks
            </NavLink>
            <NavLink to="/releases" className={({ isActive }) => `nav-tab${isActive ? " active" : ""}`}>
              <History size={15} aria-hidden="true" />
              Releases
            </NavLink>
          </nav>

          <div className="header-controls">
            <label className="sr-only" htmlFor="pack-select">
              Operational Domain Pack
            </label>
            <select
              id="pack-select"
              aria-label="Select operational domain pack"
              className="select-control"
              value={activePackId}
              onChange={(e) => onSelectPack(e.target.value)}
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
              {models.map((m) => (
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
                    ? "Run live parallel ADK agents against BigQuery, Firestore & Cloud Workflows"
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
                title="Replay verified recorded benchmarks without cloud charges"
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
              <ShieldCheck size={13} aria-hidden="true" />
              {meta?.model_armor_configured ? "Model Armor Active" : "Guardrails Optional"}
            </span>
          </div>
        </div>
      </header>

      <main className="main-content">{children}</main>
    </div>
  );
}
