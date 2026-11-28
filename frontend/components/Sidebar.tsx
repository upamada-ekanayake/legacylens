"use client";

import { useMemo } from "react";
import { riskBreakdown } from "@/lib/graphAlgo";
import type { GraphPayload, ImpactReport } from "@/lib/types";
import { FilterChecks, RISK_COLORS, ROLE_COLORS, type GraphFilters } from "./GraphCanvas";
import { IconCycle, IconSearch } from "./icons";

interface Props {
  graph: GraphPayload;
  impact: ImpactReport | null;
  selectedId: string | null;
  filters: GraphFilters;
  onFiltersChange: (filters: GraphFilters) => void;
  onSelect: (id: string) => void;
  onOpenCycleBreaker: (cycleIndex: number) => void;
}

/** `color` for bars and tints; `text` is a theme-aware color that meets WCAG AA for text. */
export function containment(score: number): { label: string; color: string; text: string } {
  if (score >= 60) return { label: "CRITICAL", color: "#e11d48", text: "var(--ll-risk-critical-text)" };
  if (score >= 30) return { label: "ELEVATED", color: "#f97316", text: "var(--ll-risk-elevated-text)" };
  return { label: "CONTAINED", color: "#10b981", text: "var(--ll-risk-contained-text)" };
}

export default function Sidebar({ graph, impact, selectedId, filters, onFiltersChange, onSelect, onOpenCycleBreaker }: Props) {
  const query = filters.query.trim().toLowerCase();
  const fanIn = useMemo(() => {
    const counts = new Map<string, number>();
    for (const e of graph.edges) counts.set(e.target, (counts.get(e.target) ?? 0) + 1);
    return counts;
  }, [graph.edges]);
  const files = useMemo(
    () => [...graph.nodes].filter((n) => !query || n.id.toLowerCase().includes(query)).sort((a, b) => a.id.localeCompare(b.id)),
    [graph.nodes, query],
  );
  const activeImpact = impact && impact.target_id === selectedId ? impact : null;
  const roleColor = (id: string) => {
    if (id === selectedId) return ROLE_COLORS.seed;
    if (activeImpact?.direct_impacts.includes(id)) return ROLE_COLORS.direct;
    if (activeImpact?.transitive_impacts.includes(id)) return ROLE_COLORS.transitive;
    return null;
  };
  const toggle = (key: keyof Omit<GraphFilters, "query">) => onFiltersChange({ ...filters, [key]: !filters[key] });

  return (
    <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 bg-white xl:flex 2xl:w-64">
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-3">
        <section>
          <h2 className="mb-2 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-slate-400">
            <span>File explorer</span>
            <span className="font-mono normal-case tracking-normal">
              {files.length}/{graph.nodes.length}
            </span>
          </h2>
          <label className="mb-2 flex h-8 items-center gap-1.5 rounded-md border border-slate-200 px-2 focus-within:border-sky-400">
            <IconSearch size={13} className="shrink-0 text-slate-400" />
            <span className="sr-only">Filter files</span>
            <input
              value={filters.query}
              onChange={(e) => onFiltersChange({ ...filters, query: e.target.value })}
              placeholder="Search files…"
              className="h-full min-w-0 flex-1 bg-transparent text-xs outline-none"
            />
          </label>
          <ul className="max-h-64 space-y-px overflow-y-auto pr-1">
            {files.map((n) => {
              const color = roleColor(n.id);
              return (
                <li key={n.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(n.id)}
                    title={n.path}
                    className={`flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-xs hover:bg-slate-50 ${
                      n.id === selectedId ? "bg-sky-50 text-sky-800" : "text-slate-700"
                    }`}
                  >
                    <span className="h-3 w-1 shrink-0 rounded-sm" style={{ background: RISK_COLORS[n.risk_level] }} />
                    <span className="min-w-0 flex-1 truncate font-mono">{n.path}</span>
                    {color && <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />}
                    {(fanIn.get(n.id) ?? 0) > 0 && (
                      <span className="shrink-0 font-mono text-[10px] text-slate-600" title="Files that import this file">
                        ←{fanIn.get(n.id)}
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
            {files.length === 0 && <li className="px-1.5 py-1 text-xs text-slate-400">No files match “{filters.query}”.</li>}
          </ul>
        </section>

        <section>
          <h2 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-slate-400">Blast filters</h2>
          <FilterChecks filters={filters} onToggle={toggle} />
        </section>

        <section>
          <h2 className="mb-2 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
            Cycle autopsy
            <span
              className={`rounded px-1 font-mono text-[10px] normal-case ${
                graph.cycles.length ? "bg-rose-100 text-rose-700" : "bg-slate-100 text-slate-600"
              }`}
            >
              {graph.cycles.length}
            </span>
          </h2>
          {graph.cycles.length === 0 ? (
            <p className="text-xs text-slate-400">No circular imports detected.</p>
          ) : (
            <ul className="space-y-1.5">
              {graph.cycles.map((c, i) => (
                <li key={c.nodes.join("|")} className="rounded-md border border-rose-200 bg-rose-50/60 p-2 text-[11px] text-rose-800">
                  <div className="mb-0.5 flex items-center gap-1">
                    <span className="flex min-w-0 flex-1 items-center gap-1 font-semibold">
                      <IconCycle size={12} className="shrink-0" /> {c.nodes.length} files in a loop
                    </span>
                    <button
                      type="button"
                      onClick={() => onOpenCycleBreaker(i)}
                      className="shrink-0 whitespace-nowrap rounded bg-white px-1.5 py-0.5 text-[10px] font-semibold text-rose-700 ring-1 ring-rose-200 hover:ring-rose-400"
                    >
                      Cycle breaker →
                    </button>
                  </div>
                  {/* Members of the strongly connected component (sorted), not an import path: the simulator shows the real loop. */}
                  <button
                    type="button"
                    onClick={() => onSelect(c.nodes[0])}
                    className="block w-full text-left font-mono text-rose-700 hover:underline [overflow-wrap:anywhere]"
                    title={`${c.description}. Click to trace ${c.nodes[0]}.`}
                  >
                    {c.nodes.join(", ")}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <div className="shrink-0 border-t border-slate-200 p-3">
        {activeImpact ? (
          <>
            <div className="mb-1 flex items-center justify-between text-xs whitespace-nowrap">
              <span className="font-medium text-slate-700">Blast containment</span>
              <span className="font-bold" style={{ color: containment(activeImpact.risk_score).text }}>
                {containment(activeImpact.risk_score).label}
              </span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
              <div
                className="h-full rounded-full transition-all"
                style={{ width: `${activeImpact.risk_score}%`, background: containment(activeImpact.risk_score).color }}
              />
            </div>
            <p className="mt-1 text-[11px] text-slate-500" title={riskBreakdown(activeImpact)}>
              Risk score {activeImpact.risk_score}/100 (heuristic): {activeImpact.direct_impacts.length} direct ×20 +{" "}
              {activeImpact.transitive_impacts.length} transitive ×10
            </p>
          </>
        ) : (
          <p className="text-[11px] text-slate-400">Select a file to measure its blast containment.</p>
        )}
      </div>
    </aside>
  );
}
