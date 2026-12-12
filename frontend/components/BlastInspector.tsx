"use client";

import { useMemo, useState } from "react";
import { functionFocusLine, getFunctionSubgraph, refactoringWaves, riskBreakdown } from "@/lib/graphAlgo";
import type { CodeEdge, CodeNode, GraphPayload, ImpactReport, RiskLevel, SymbolInfo, SymbolKind } from "@/lib/types";
import { copyMarkdownReport, copyMermaidDiagram, exportManifest, exportSarif, useCopyFeedback } from "./ExportMenu";
import { RISK_COLORS, ROLE_COLORS } from "./GraphCanvas";
import { IconChevronDown, IconCycle, IconDiff, IconDownload, IconFile, IconSparkle, IconSpinner, IconWaves } from "./icons";
import { containment } from "./Sidebar";
import SourcePreview from "./SourcePreview";

interface Props {
  graph: GraphPayload;
  selectedId: string | null;
  impact: ImpactReport | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onSelect: (id: string) => void;
  onSimulate: () => void;
  onAskAbout: (id: string) => void;
  /** Focus a symbol: selects `fileId` if needed, opens the source preview and highlights the symbol's line. */
  onFocusSymbol: (fileId: string, name: string) => void;
  /** Open the source preview at an exact line (used by the internal-function view). */
  onFocusLine: (fileId: string, line: number) => void;
  /** Trace this file to its data stores / config keys through the graph (AI intent trace_flow). */
  onTraceFlow: (fileId: string, target: string) => void;
  focus: { id: string; line: number; seq: number } | null;
  previewOpen: boolean;
  onTogglePreview: () => void;
  /** Where the shown impact came from: in-browser preview (syncing / engine unreachable) or the backend engine. */
  impactOrigin: "local" | "engine";
  syncing: boolean;
}

function RefactoringWaves({ graph, selectedId, onSelect }: { graph: GraphPayload; selectedId: string | null; onSelect: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const waves = useMemo(() => refactoringWaves(graph), [graph]);
  const selectedWave = selectedId ? waves.findIndex((w) => w.some((g) => g.files.includes(selectedId))) : -1;
  const MAX_GROUPS = 16;
  return (
    <section className="overflow-hidden rounded-lg border border-slate-200">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 whitespace-nowrap bg-slate-50 px-3 py-2 text-left text-xs font-semibold text-slate-800 hover:bg-slate-100"
      >
        <IconChevronDown size={13} className={`shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
        <IconWaves size={13} className="shrink-0 text-sky-600" />
        Refactoring Waves (dependency-first)
        <span
          className="ml-auto min-w-0 truncate font-mono text-[10px] font-normal text-slate-400"
          title={selectedWave >= 0 ? `This file is in wave ${selectedWave + 1} of ${waves.length}` : undefined}
        >
          {selectedWave >= 0 ? `wave ${selectedWave + 1} of ${waves.length}` : `${waves.length} waves`}
        </span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-slate-200 p-3" aria-label="Refactoring waves">
          <p className="text-[11px] text-slate-500">
            Dependency-first order from the parsed graph. Files in one wave only depend on earlier waves, so each wave can ship as parallel PRs.
            Circular dependencies are grouped and must change together.
          </p>
          <ol className="space-y-2">
            {waves.map((wave, i) => (
              <li key={i} className={`rounded-md border p-2 ${i === selectedWave ? "border-sky-300 bg-sky-50/60" : "border-slate-100"}`}>
                <p className="mb-1 flex items-center gap-1.5 whitespace-nowrap text-[11px] font-semibold text-slate-700">
                  Wave {i + 1}
                  <span className="font-normal text-slate-400">
                    {wave.length} {wave.length === 1 ? "PR" : "parallel PRs"}
                  </span>
                </p>
                <div className="flex flex-wrap gap-1">
                  {wave.slice(0, MAX_GROUPS).map((group) =>
                    group.cycle ? (
                      <span key={group.files.join("|")} className="flex max-w-full flex-wrap items-center gap-1 rounded bg-rose-50 px-1.5 py-0.5 ring-1 ring-rose-200" title="Circular dependency: change together">
                        <IconCycle size={10} className="text-rose-600" />
                        {group.files.map((id) => (
                          <WaveFile key={id} id={id} selected={id === selectedId} onSelect={onSelect} />
                        ))}
                      </span>
                    ) : (
                      <WaveFile key={group.files[0]} id={group.files[0]} selected={group.files[0] === selectedId} onSelect={onSelect} />
                    ),
                  )}
                  {wave.length > MAX_GROUPS && <span className="text-[10px] text-slate-400">+{wave.length - MAX_GROUPS} more</span>}
                </div>
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}

function WaveFile({ id, selected, onSelect }: { id: string; selected: boolean; onSelect: (id: string) => void }) {
  return (
    <button
      type="button"
      onClick={() => onSelect(id)}
      title={`Trace ${id}`}
      className={`max-w-full truncate rounded px-1.5 py-px font-mono text-[10px] ring-1 ${
        selected ? "bg-sky-100 text-sky-800 ring-sky-300" : "bg-white text-slate-700 ring-slate-200 hover:ring-sky-300"
      }`}
    >
      {id}
    </button>
  );
}

const RISK_BADGE: Record<RiskLevel, string> = {
  high: "bg-rose-50 text-rose-700 ring-rose-200",
  medium: "bg-amber-50 text-amber-700 ring-amber-200",
  low: "bg-emerald-50 text-emerald-700 ring-emerald-200",
};

const KIND_STYLE: Record<SymbolKind, { label: string; className: string }> = {
  function: { label: "fn", className: "bg-sky-50 text-sky-700 ring-sky-200" },
  class: { label: "class", className: "bg-violet-50 text-violet-700 ring-violet-200" },
  interface: { label: "iface", className: "bg-indigo-50 text-indigo-700 ring-indigo-200" },
  type: { label: "type", className: "bg-indigo-50 text-indigo-700 ring-indigo-200" },
  enum: { label: "enum", className: "bg-indigo-50 text-indigo-700 ring-indigo-200" },
  constant: { label: "const", className: "bg-slate-100 text-slate-700 ring-slate-200" },
  variable: { label: "var", className: "bg-slate-100 text-slate-600 ring-slate-200" },
  route: { label: "route", className: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
};
/** Used if a newer backend sends a symbol kind this build does not know yet. */
const FALLBACK_KIND = { label: "sym", className: "bg-slate-100 text-slate-600 ring-slate-200" };

const LANGUAGE_LABEL = { python: "Python", typescript: "TypeScript", javascript: "JavaScript", go: "Go", java: "Java", csharp: "C#", php: "PHP" } as const;
const SYMBOL_PREVIEW = 8;

function RiskBadge({ level }: { level: RiskLevel }) {
  return (
    <span className={`shrink-0 whitespace-nowrap rounded px-1.5 py-px font-mono text-[10px] font-semibold uppercase ring-1 ${RISK_BADGE[level]}`}>
      {level}
    </span>
  );
}

function SymbolChip({ name, tone = "slate", onClick }: { name: string; tone?: "slate" | "orange"; onClick?: () => void }) {
  const className = `max-w-full truncate rounded px-1.5 py-px font-mono text-[10px] ring-1 ${
    tone === "orange" ? "bg-orange-50 text-orange-800 ring-orange-200" : "bg-slate-50 text-slate-700 ring-slate-200"
  }`;
  if (!onClick) {
    return (
      <span className={className} title={name}>
        {name}
      </span>
    );
  }
  return (
    <button type="button" onClick={onClick} className={`${className} hover:ring-sky-300 hover:text-sky-800`} title={`Show ${name} in source`}>
      {name}
    </button>
  );
}

function SectionTitle({ color, title, right }: { color?: string; title: string; right?: string }) {
  return (
    <h3 className="mb-1.5 flex items-center gap-1.5 whitespace-nowrap text-xs font-semibold text-slate-800">
      {color && <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />}
      {title}
      {right && <span className="ml-auto font-mono text-[10px] font-normal text-slate-400">{right}</span>}
    </h3>
  );
}

const FUNCTION_PREVIEW = 15;

/**
 * The function-level view of one file, kept out of the main canvas on purpose: only this file's
 * function nodes and the `calls` edges between them are drawn, as rows. The main graph stays
 * file-level, so a large repo can never freeze the canvas from here.
 */
function InternalFunctions({
  graph,
  filePath,
  activeLine,
  onFocusLine,
}: {
  graph: GraphPayload;
  filePath: string;
  activeLine: number | null;
  onFocusLine: (fileId: string, line: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const { nodes, edges } = useMemo(() => getFunctionSubgraph(graph, filePath), [graph, filePath]);
  const [expanded, setExpanded] = useState(false);
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const callees = useMemo(() => {
    const map = new Map<string, CodeNode[]>();
    for (const e of edges) {
      const target = byId.get(e.target);
      if (!target) continue;
      if (!map.has(e.source)) map.set(e.source, []);
      map.get(e.source)!.push(target);
    }
    return map;
  }, [edges, byId]);
  const shown = expanded ? nodes : nodes.slice(0, FUNCTION_PREVIEW);

  const focus = (node: CodeNode) => {
    const line = functionFocusLine(node);
    if (line !== null) onFocusLine(filePath, line);
  };

  return (
    <section className="overflow-hidden rounded-lg border border-slate-200">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 whitespace-nowrap bg-slate-50 px-3 py-2 text-left text-xs font-semibold text-slate-800 hover:bg-slate-100"
      >
        <IconChevronDown size={13} className={`shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
        Internal functions
        <span className="ml-auto font-mono text-[10px] font-normal text-slate-400">
          {nodes.length} {nodes.length === 1 ? "function" : "functions"} · {edges.length} {edges.length === 1 ? "call" : "calls"}
        </span>
      </button>
      {open &&
        (nodes.length === 0 ? (
          <p className="border-t border-slate-200 px-3 py-2 text-xs text-slate-500">
            No internal function calls were parsed for this file.
          </p>
        ) : (
          <>
            <ul className="divide-y divide-slate-100 border-t border-slate-200">
              {shown.map((fn) => {
                const line = functionFocusLine(fn);
                const targets = callees.get(fn.id) ?? [];
                return (
                  <li key={fn.id} className="px-3 py-1.5">
                    <div className="flex items-center gap-2">
                      <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-sky-500" aria-hidden />
                      <button
                        type="button"
                        onClick={() => focus(fn)}
                        disabled={line === null}
                        title={line === null ? "Line not reported by the parser" : `Show ${fn.label} at line ${line}`}
                        className={`min-w-0 flex-1 truncate text-left font-mono text-xs text-slate-800 hover:text-sky-700 disabled:cursor-default disabled:text-slate-400 ${
                          line !== null && line === activeLine ? "text-amber-700" : ""
                        }`}
                      >
                        {fn.label}
                      </button>
                      {line !== null && <span className="shrink-0 font-mono text-[10px] text-slate-400">L{line}</span>}
                    </div>
                    {targets.length > 0 && (
                      <p className="mt-0.5 flex flex-wrap items-center gap-1 pl-3.5 text-[10px] text-slate-500">
                        calls
                        {targets.map((target) => (
                          <button
                            key={target.id}
                            type="button"
                            onClick={() => focus(target)}
                            title={`Show ${target.label} at line ${functionFocusLine(target) ?? "?"}`}
                            className="max-w-full truncate rounded bg-slate-50 px-1.5 py-px font-mono text-[10px] text-slate-700 ring-1 ring-slate-200 hover:ring-sky-300 hover:text-sky-800"
                          >
                            {target.label}
                          </button>
                        ))}
                      </p>
                    )}
                  </li>
                );
              })}
            </ul>
            {nodes.length > FUNCTION_PREVIEW && (
              <button
                type="button"
                onClick={() => setExpanded((e) => !e)}
                className="w-full border-t border-slate-200 bg-white px-3 py-1.5 text-[11px] font-medium text-sky-700 hover:bg-slate-50"
              >
                {expanded ? "Show fewer" : `Show all ${nodes.length}`}
              </button>
            )}
          </>
        ))}
    </section>
  );
}

function SymbolList({
  symbols,
  usedNames,
  activeLine,
  onFocus,
}: {
  symbols: SymbolInfo[];
  usedNames: Set<string>;
  activeLine: number | null;
  onFocus: (name: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? symbols : symbols.slice(0, SYMBOL_PREVIEW);
  return (
    <section>
      <SectionTitle title={`Defined symbols (${symbols.length})`} right="parsed from source" />
      {symbols.length === 0 ? (
        <p className="rounded-md border border-dashed border-slate-200 px-3 py-2 text-xs text-slate-400">
          No top-level functions, classes or constants found.
        </p>
      ) : (
        <ul className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200">
          {shown.map((s) => (
            <li key={`${s.kind}:${s.name}`}>
              <button
                type="button"
                onClick={() => onFocus(s.name)}
                title={`Show ${s.name} at line ${s.line}`}
                className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs hover:bg-slate-50 ${s.line === activeLine ? "bg-amber-50" : ""}`}
              >
                <span className={`w-11 shrink-0 rounded px-1 py-px text-center font-mono text-[10px] ring-1 ${(KIND_STYLE[s.kind] ?? FALLBACK_KIND).className}`}>
                  {(KIND_STYLE[s.kind] ?? FALLBACK_KIND).label}
                </span>
                <code className={`min-w-0 flex-1 truncate font-mono ${s.exported ? "text-slate-800" : "text-slate-400"}`}>{s.name}</code>
                {usedNames.has(s.name) && (
                  <span className="shrink-0 rounded bg-orange-50 px-1 text-[10px] font-medium text-orange-700" title="Referenced by a direct dependent">
                    used
                  </span>
                )}
                {!s.exported && <span className="shrink-0 text-[10px] text-slate-400">private</span>}
                <span className="w-10 shrink-0 text-right font-mono text-[10px] text-sky-700">L{s.line}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {symbols.length > SYMBOL_PREVIEW && (
        <button type="button" onClick={() => setExpanded((e) => !e)} className="mt-1 text-[11px] font-medium text-sky-700 hover:underline">
          {expanded ? "Show fewer" : `Show all ${symbols.length} symbols`}
        </button>
      )}
    </section>
  );
}

function ImpactList({
  title,
  ids,
  color,
  depth,
  nodes,
  usage,
  onSelect,
  onFocusUsed,
}: {
  title: string;
  ids: string[];
  color: string;
  depth: string;
  nodes: Map<string, CodeNode>;
  usage?: Record<string, string[]>;
  onSelect: (id: string) => void;
  /** Click on a "uses" chip: focus that symbol in the selected (target) file. */
  onFocusUsed?: (name: string) => void;
}) {
  return (
    <section>
      <SectionTitle color={color} title={`${title} (${ids.length} ${ids.length === 1 ? "file" : "files"})`} right={depth} />
      {ids.length === 0 ? (
        <p className="rounded-md border border-dashed border-slate-200 px-3 py-2 text-xs text-slate-400">None in parsed imports.</p>
      ) : (
        <ul className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200">
          {ids.map((id) => {
            const node = nodes.get(id);
            const used = usage?.[id] ?? [];
            return (
              <li key={id} className="flex items-start gap-2 px-3 py-2 hover:bg-slate-50">
                <span className="mt-0.5 h-6 w-1 shrink-0 rounded-sm" style={{ background: color }} />
                <div className="min-w-0 flex-1">
                  <button type="button" onClick={() => onSelect(id)} className="block w-full text-left" title={`Trace ${id}`}>
                    <span className="block truncate font-mono text-xs text-slate-800">{id}</span>
                    {node?.summary && <span className="block truncate text-[11px] text-slate-500">{node.summary}</span>}
                  </button>
                  {used.length > 0 && (
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      <span className="text-[10px] text-slate-400">uses</span>
                      {used.map((name) => (
                        <SymbolChip key={name} name={name} tone="orange" onClick={onFocusUsed ? () => onFocusUsed(name) : undefined} />
                      ))}
                    </div>
                  )}
                </div>
                {node && <RiskBadge level={node.risk_level} />}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function ImportsSection({
  outgoing,
  external,
  onSelect,
  onFocusSymbol,
}: {
  outgoing: CodeEdge[];
  external: string[];
  onSelect: (id: string) => void;
  onFocusSymbol: (fileId: string, name: string) => void;
}) {
  if (outgoing.length === 0 && external.length === 0) return null;
  return (
    <section>
      <SectionTitle title={`Imports (${outgoing.length} in repo · ${external.length} external)`} />
      {outgoing.length > 0 && (
        <ul className="mb-2 divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200">
          {outgoing.map((e) => (
            <li key={e.target} className="px-3 py-1.5 hover:bg-slate-50">
              <button type="button" onClick={() => onSelect(e.target)} className="flex w-full items-center gap-1.5 text-left text-xs" title={`Trace ${e.target}`}>
                <span className="shrink-0 font-mono text-[10px] text-slate-400">{e.relation === "calls" ? "HTTP →" : "→"}</span>
                <span className="min-w-0 truncate font-mono text-slate-800">{e.target}</span>
              </button>
              {(e.symbols?.length ?? 0) > 0 && (
                <div className="mt-1 flex flex-wrap gap-1 pl-5">
                  {e.symbols!.map((name) => (
                    <SymbolChip key={name} name={name} onClick={() => onFocusSymbol(e.target, name)} />
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {external.length > 0 && (
        <div className="flex flex-wrap gap-1" title="Imports that did not resolve to an analyzed file: packages, stdlib, or files outside the analyzed set">
          {external.map((spec) => (
            <span key={spec} className="max-w-full truncate rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-600">
              {spec}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}

export default function BlastInspector({
  graph,
  selectedId,
  impact,
  loading,
  error,
  onRetry,
  onSelect,
  onSimulate,
  onAskAbout,
  onFocusSymbol,
  onFocusLine,
  onTraceFlow,
  focus,
  previewOpen,
  onTogglePreview,
  impactOrigin,
  syncing,
}: Props) {
  const nodes = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph.nodes]);
  const hotspots = useMemo(() => {
    const fanIn = new Map<string, number>();
    for (const e of graph.edges) if (e.source !== e.target) fanIn.set(e.target, (fanIn.get(e.target) ?? 0) + 1);
    return [...fanIn.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 5);
  }, [graph.edges]);
  const [copyState, runCopy] = useCopyFeedback();
  const [mermaidState, runMermaidCopy] = useCopyFeedback();

  const node = selectedId ? nodes.get(selectedId) : undefined;
  const activeImpact = impact && impact.target_id === selectedId ? impact : null;
  const cycles = selectedId ? graph.cycles.filter((c) => c.nodes.includes(selectedId)) : [];
  const outgoing = selectedId ? graph.edges.filter((e) => e.source === selectedId && e.target !== selectedId) : [];
  const fanIn = selectedId ? graph.edges.filter((e) => e.target === selectedId && e.source !== selectedId).length : 0;
  const usedNames = new Set(Object.values(activeImpact?.direct_symbol_usage ?? {}).flat());
  const symbols = node?.symbols ?? [];
  const focusLine = focus && focus.id === selectedId ? focus.line : null;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {!node ? (
          <div className="space-y-4">
            <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4 text-center text-xs text-slate-500">
              <IconFile size={20} className="mx-auto mb-2 text-slate-400" />
              Click a file in the graph or explorer to compute its blast radius.
            </div>
            {hotspots.length > 0 && (
              <section>
                <SectionTitle title="Most-imported files" />
                <ul className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200">
                  {hotspots.map(([id, count]) => (
                    <li key={id}>
                      <button type="button" onClick={() => onSelect(id)} className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50">
                        <span className="min-w-0 flex-1 truncate font-mono text-slate-800">{id}</span>
                        <span className="shrink-0 whitespace-nowrap text-slate-500">
                          {count} {count === 1 ? "importer" : "importers"}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <RefactoringWaves graph={graph} selectedId={null} onSelect={onSelect} />
          </div>
        ) : (
          <>
            <section className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
              <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-sky-700">
                    Detonation target
                  </p>
                  <p className="truncate font-mono text-sm font-semibold text-slate-900" title={node.path}>
                    {node.path}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-500">{node.summary || "No module docstring or header comment found in source."}</p>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
                    <RiskBadge level={node.risk_level} />
                    {node.language && (
                      <span className="whitespace-nowrap rounded bg-slate-100 px-1.5 py-px font-mono text-slate-600">{LANGUAGE_LABEL[node.language]}</span>
                    )}
                    {typeof node.lines === "number" && (
                      <span className="whitespace-nowrap rounded bg-slate-100 px-1.5 py-px font-mono text-slate-600">{node.lines} lines</span>
                    )}
                    <span className="whitespace-nowrap rounded bg-slate-100 px-1.5 py-px font-mono text-slate-600">{symbols.length} symbols</span>
                    <span className="flex items-center gap-1 whitespace-nowrap rounded bg-slate-100 px-1.5 py-px font-mono text-slate-600">
                      <span className="h-1.5 w-1.5 rounded-full" style={{ background: RISK_COLORS[node.risk_level] }} />
                      fan-in {fanIn}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => onAskAbout(node.id)}
                    title="Switch to Archaeologist AI and ask what breaks if this file changes (answer cites the parsed graph)"
                    className="mt-2 inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-md border border-violet-200 bg-violet-50 px-2.5 text-[11px] font-semibold text-violet-700 hover:bg-violet-100"
                  >
                    <IconSparkle size={12} /> Ask AI about this file
                  </button>
                  {(graph.nodes.some((n) => n.node_type === "db_table") ||
                    graph.nodes.some((n) => n.node_type === "config_key")) && (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {graph.nodes.some((n) => n.node_type === "db_table") && (
                        <button
                          type="button"
                          onClick={() => onTraceFlow(node.id, "database")}
                          title="Ask the AI to trace the shortest graph path from this file to a database table"
                          className="inline-flex h-6 items-center gap-1 whitespace-nowrap rounded-md border border-sky-200 bg-sky-50 px-2 text-[10px] font-semibold text-sky-700 hover:bg-sky-100"
                        >
                          Trace to database
                        </button>
                      )}
                      {graph.nodes.some((n) => n.node_type === "config_key") && (
                        <button
                          type="button"
                          onClick={() => onTraceFlow(node.id, "config_key")}
                          title="Ask the AI to trace the shortest graph path from this file to a config key"
                          className="inline-flex h-6 items-center gap-1 whitespace-nowrap rounded-md border border-sky-200 bg-sky-50 px-2 text-[10px] font-semibold text-sky-700 hover:bg-sky-100"
                        >
                          Trace to config
                        </button>
                      )}
                    </div>
                  )}
                </div>
                <div
                  className="flex w-20 shrink-0 flex-col items-center rounded-lg border border-slate-200 px-2 py-1.5"
                  title={
                    activeImpact
                      ? riskBreakdown(activeImpact)
                      : "Blast-radius score (heuristic): 20 per direct + 10 per transitive dependent in the parsed graph, capped at 100"
                  }
                >
                  {loading && !activeImpact ? (
                    <IconSpinner size={20} className="my-2 text-sky-500" />
                  ) : activeImpact ? (
                    <>
                      <span className="text-2xl font-bold leading-none tabular-nums" style={{ color: containment(activeImpact.risk_score).text }}>
                        {activeImpact.risk_score}
                      </span>
                      <span className="text-[10px] text-slate-400">/ 100</span>
                      <span className="mt-0.5 text-[8px] font-semibold tracking-wide text-slate-400">HEURISTIC</span>
                      <span className="mt-0.5 whitespace-nowrap text-[9px] font-bold" style={{ color: containment(activeImpact.risk_score).text }}>
                        {containment(activeImpact.risk_score).label}
                      </span>
                      <span
                        data-impact-origin={syncing ? "syncing" : impactOrigin}
                        className="mt-1 whitespace-nowrap text-[9px] text-slate-400"
                        title={
                          impactOrigin === "engine"
                            ? "Confirmed by the backend engine"
                            : "Computed instantly in your browser from the parsed graph (same algorithm as the engine)"
                        }
                      >
                        {syncing ? "syncing…" : impactOrigin === "engine" ? "engine ✓" : "in-browser"}
                      </span>
                    </>
                  ) : (
                    <span className="py-2 text-lg text-slate-300" aria-hidden="true">—</span>
                  )}
                </div>
              </div>
            </section>

            {error && (
              <div
                role={activeImpact ? "status" : "alert"}
                className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs ${
                  activeImpact ? "border-amber-200 bg-amber-50 text-amber-900" : "border-rose-200 bg-rose-50 text-rose-800"
                }`}
              >
                <span className="min-w-0 flex-1">{error}</span>
                <button type="button" onClick={onRetry} className="shrink-0 font-semibold underline">
                  Retry
                </button>
              </div>
            )}

            {cycles.map((c) => (
              <div key={c.nodes.join("|")} className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
                <p className="mb-1 flex items-center gap-1.5 font-semibold">
                  <IconCycle size={13} /> Circular dependency loop detected
                </p>
                <p className="break-words">
                  Files in the loop: <code className="font-mono">{c.nodes.join(", ")}</code>. Changes here can ripple back into this file.
                </p>
              </div>
            ))}

            {activeImpact && (
              <>
                <ImpactList
                  title="Direct impact"
                  ids={activeImpact.direct_impacts}
                  color={ROLE_COLORS.direct}
                  depth="L1"
                  nodes={nodes}
                  usage={activeImpact.direct_symbol_usage}
                  onSelect={onSelect}
                  onFocusUsed={(name) => onFocusSymbol(node.id, name)}
                />
                <ImpactList
                  title="Transitive impact"
                  ids={activeImpact.transitive_impacts}
                  color={ROLE_COLORS.transitive}
                  depth="L2+"
                  nodes={nodes}
                  onSelect={onSelect}
                />
                {activeImpact.notes && <p className="text-[11px] text-slate-500">{activeImpact.notes}</p>}
              </>
            )}

            <SymbolList
              key={node.id}
              symbols={symbols}
              usedNames={usedNames}
              activeLine={focusLine}
              onFocus={(name) => onFocusSymbol(node.id, name)}
            />
            <SourcePreview
              key={`src:${node.id}`}
              node={node}
              open={previewOpen}
              onToggle={onTogglePreview}
              highlightLine={focusLine}
              focusSeq={focus?.seq ?? 0}
            />
            <InternalFunctions graph={graph} filePath={node.id} activeLine={focusLine} onFocusLine={onFocusLine} />
            <ImportsSection outgoing={outgoing} external={node.external_imports ?? []} onSelect={onSelect} onFocusSymbol={onFocusSymbol} />
            <RefactoringWaves graph={graph} selectedId={node.id} onSelect={onSelect} />
          </>
        )}
      </div>

      <div className="shrink-0 space-y-2 border-t border-slate-200 bg-white p-3">
        <button
          type="button"
          onClick={onSimulate}
          disabled={!activeImpact}
          title={activeImpact ? "Predict which files break for a given change" : "Select a file first"}
          className="flex h-9 w-full items-center justify-center gap-1.5 rounded-lg bg-rose-600 text-xs font-semibold text-white shadow-sm hover:bg-rose-700 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <IconDiff size={14} /> Simulate Breaking Diff
        </button>
        <div className="flex gap-2 [&>button]:h-8 [&>button]:flex-auto [&>button]:px-2">
          <button
            type="button"
            onClick={() => void runCopy(() => copyMarkdownReport(graph, activeImpact))}
            className="flex h-8 items-center justify-center gap-1 whitespace-nowrap rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50"
            title="Copy a Markdown blast-radius report for a PR or issue"
          >
            {copyState === "copied" ? "Copied ✓" : copyState === "failed" ? "Copy failed" : "Copy MD"}
          </button>
          <button
            type="button"
            onClick={() => void runMermaidCopy(() => copyMermaidDiagram(graph, activeImpact))}
            className="flex h-8 items-center justify-center gap-1 whitespace-nowrap rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50"
            title="Copy a GitHub-native Mermaid flowchart (grouped by folder; blast radius and cycles highlighted)"
          >
            {mermaidState === "copied" ? "Copied ✓" : mermaidState === "failed" ? "Copy failed" : "Copy Mermaid"}
          </button>
          <button
            type="button"
            onClick={() => exportSarif(graph, activeImpact)}
            className="flex h-8 items-center justify-center gap-1 whitespace-nowrap rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50"
            title="Download SARIF 2.1.0"
          >
            <IconDownload size={13} /> SARIF
          </button>
          <button
            type="button"
            onClick={() => exportManifest(graph, activeImpact)}
            className="flex h-8 items-center justify-center gap-1 whitespace-nowrap rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50"
            title="Download the blast manifest as JSON"
          >
            <IconDownload size={13} /> JSON
          </button>
        </div>
      </div>
    </div>
  );
}
