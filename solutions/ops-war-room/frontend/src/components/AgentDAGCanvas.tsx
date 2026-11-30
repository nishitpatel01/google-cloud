import { Cpu } from "lucide-react";
import { useState } from "react";
import type { AgentDAGNode, PackSummary, StageEvent } from "../types/warroom";
import { formatDurationMs } from "../utils/format";

interface AgentDAGCanvasProps {
  pack: PackSummary;
  dagNodes: AgentDAGNode[];
  stageEvents: StageEvent[];
  isRunning: boolean;
}

interface NodeLayout {
  nodeId: string;
  x: number;
  y: number;
  w: number;
  h: number;
  defaultLabel: string;
  defaultSub: string;
}

export function AgentDAGCanvas({ pack, dagNodes, stageEvents, isRunning }: AgentDAGCanvasProps) {
  const [selectedId, setSelectedId] = useState<string>("telemetry_sql_agent");

  const specs = pack.specialists;
  const layouts: NodeLayout[] = [
    {
      nodeId: "coordinator",
      x: 16,
      y: 132,
      w: 184,
      h: 94,
      defaultLabel: "ADK Coordinator",
      defaultSub: "Sequential Pipeline Root",
    },
    {
      nodeId: "telemetry_sql_agent",
      x: 264,
      y: 18,
      w: 312,
      h: 92,
      defaultLabel: specs[0]?.display_name ?? "Telemetry SQL Agent",
      defaultSub: "BigQuery + Log Quarantine",
    },
    {
      nodeId: "intel_mcp_agent",
      x: 264,
      y: 133,
      w: 312,
      h: 92,
      defaultLabel: specs[1]?.display_name ?? "Intel & MCP Agent",
      defaultSub: "Public Intel + Runbooks",
    },
    {
      nodeId: "blast_radius_agent",
      x: 264,
      y: 248,
      w: 312,
      h: 92,
      defaultLabel: specs[2]?.display_name ?? "Blast-Radius Analyst",
      defaultSub: "SLA, Margin Floor & Change Cal",
    },
    {
      nodeId: "review_and_critique_agent",
      x: 642,
      y: 132,
      w: 246,
      h: 94,
      defaultLabel: "Review & Critique Verifier",
      defaultSub: "O(C+R) Provenance + Injection Gate",
    },
  ];

  const byId = new Map(dagNodes.map((n) => [n.node_id, n]));

  const liveNodeState = (nodeId: string): "idle" | "running" | "completed" => {
    const fin = byId.get(nodeId);
    if (fin) return "completed";
    const matching = stageEvents.filter((e) => e.agent_node === nodeId);
    if (matching.some((e) => e.status === "completed")) return "completed";
    if (matching.some((e) => e.status === "started")) return "running";
    if (isRunning && nodeId === "coordinator") return "running";
    return "idle";
  };

  const selectedNode = byId.get(selectedId) ?? null;
  const selectedLayout = layouts.find((l) => l.nodeId === selectedId) ?? layouts[1];

  const edges = [
    { id: "e1", d: "M 200 179 C 232 179, 232 64, 264 64", target: "telemetry_sql_agent" },
    { id: "e2", d: "M 200 179 L 264 179", target: "intel_mcp_agent" },
    { id: "e3", d: "M 200 179 C 232 179, 232 294, 264 294", target: "blast_radius_agent" },
    { id: "e4", d: "M 576 64 C 608 64, 608 179, 642 179", target: "review_and_critique_agent" },
    { id: "e5", d: "M 576 179 L 642 179", target: "review_and_critique_agent" },
    { id: "e6", d: "M 576 294 C 608 294, 608 179, 642 179", target: "review_and_critique_agent" },
  ];

  return (
    <div className="card">
      <div className="card-header">
        <h3 className="card-title">
          <Cpu size={15} aria-hidden="true" />
          Live Parallel Agent DAG (Google ADK 2.15 Fan-Out)
        </h3>
        <div className="row-wrap">
          <span className="badge badge-info">3 Specialists Concurrent</span>
          <span className="badge">Click any agent to inspect SQL / MCP payload</span>
        </div>
      </div>

      <div className="dag-wrapper">
        <svg className="dag-svg" viewBox="0 0 904 360" role="img" aria-label="Parallel Multi-Agent War Room DAG">
          {edges.map((e) => {
            const active = liveNodeState(e.target) !== "idle";
            return (
              <path
                key={e.id}
                d={e.d}
                className={active ? "dag-edge-active" : "dag-edge"}
              />
            );
          })}

          {layouts.map((l) => {
            const st = liveNodeState(l.nodeId);
            const node = byId.get(l.nodeId);
            const isSel = selectedId === l.nodeId;
            const rectClass =
              st === "running"
                ? `dag-node-rect-running${isSel ? " dag-node-rect-selected" : ""}`
                : st === "completed"
                  ? `dag-node-rect-completed${isSel ? " dag-node-rect-selected" : ""}`
                  : `dag-node-rect${isSel ? " dag-node-rect-selected" : ""}`;
            const statusText =
              st === "completed" && node
                ? `DONE · ${formatDurationMs(node.duration_ms)} · ${node.records_returned} items`
                : st === "running"
                  ? "EXECUTING IN PARALLEL..."
                  : "READY";
            const rawLabel = node?.label ?? l.defaultLabel;
            const label = rawLabel.length > 38 ? `${rawLabel.slice(0, 37)}…` : rawLabel;
            const rawSub = node?.tool_name || l.defaultSub;
            const sub = rawSub.length > 42 ? `${rawSub.slice(0, 41)}…` : rawSub;

            return (
              <g
                key={l.nodeId}
                className="dag-node-group"
                onClick={() => setSelectedId(l.nodeId)}
              >
                <rect x={l.x} y={l.y} width={l.w} height={l.h} className={rectClass} />
                <text x={l.x + 12} y={l.y + 26} className="dag-node-title">
                  {label}
                </text>
                <text x={l.x + 12} y={l.y + 48} className="dag-node-sub">
                  {sub}
                </text>
                <text x={l.x + 12} y={l.y + 74} className="dag-node-status">
                  {statusText}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="dag-detail-box">
        <div className="row-wrap">
          <strong>{selectedNode?.label ?? selectedLayout.defaultLabel}</strong>
          <span className="badge">{selectedNode?.tool_name || selectedLayout.defaultSub}</span>
          {selectedNode && (
            <span className="badge badge-verified">
              {formatDurationMs(selectedNode.duration_ms)} · {selectedNode.records_returned} records
            </span>
          )}
        </div>
        <p className="stage-sub">
          {selectedNode?.summary ??
            "Click 'Run War Room Investigation' to trace live parallel specialist execution and inspect tool payloads."}
        </p>
        {selectedNode?.sql_or_payload && (
          <pre className="code-block">{selectedNode.sql_or_payload}</pre>
        )}
      </div>
    </div>
  );
}
