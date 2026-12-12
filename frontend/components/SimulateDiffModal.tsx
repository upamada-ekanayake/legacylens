"use client";

import { useEffect, useMemo, useState } from "react";
import { copyText } from "@/lib/clipboard";
import { cycleBreakPlan, cyclePath, symbolImpact } from "@/lib/graphAlgo";
import { askArchaeologist } from "@/lib/api";
import { breakCycleQuestion, refactorDiffQuestion } from "@/lib/questions";
import { contractsPath, planExtraction, validateAiPatch, type TemplateResult } from "@/lib/refactorDiff";
import type { CodeEdge, GraphPayload, PatchVerification, SymbolKind } from "@/lib/types";
import { verifyPatch } from "@/lib/api";
import { IconCycle, IconDiff, IconSparkle, IconSpinner, IconX } from "./icons";

type Tab = "symbol" | "cycle";
type ChangeKind = "remove" | "signature" | "behavior" | "delete";
type Verdict = "break" | "retest" | "watch";

const CHANGES: Record<ChangeKind, { label: string; direct: Verdict; transitive: Verdict; wholeFileOnly?: boolean }> = {
  remove: { label: "Remove / rename", direct: "break", transitive: "retest" },
  signature: { label: "Change signature", direct: "break", transitive: "retest" },
  behavior: { label: "Change behavior", direct: "retest", transitive: "watch" },
  delete: { label: "Delete file", direct: "break", transitive: "retest", wholeFileOnly: true },
};

const VERDICT: Record<Verdict, { label: string; className: string; text: string }> = {
  break: { label: "BREAKS", className: "bg-rose-100 text-rose-700", text: "references it directly; likely to break" },
  retest: { label: "RE-TEST", className: "bg-orange-100 text-orange-700", text: "needs re-testing" },
  watch: { label: "WATCH", className: "bg-yellow-100 text-yellow-800", text: "may change behavior" },
};

const KIND_LABEL: Record<SymbolKind, string> = {
  function: "fn", class: "class", interface: "iface", type: "type", enum: "enum", constant: "const", variable: "var", route: "route",
};

interface Props {
  graph: GraphPayload;
  targetId: string | null;
  initialTab: Tab;
  initialCycle?: number;
  onClose: () => void;
  onFocusCycle: (files: string[]) => void;
  onSelect: (id: string) => void;
  /** Close the simulator, switch to the Archaeologist tab and submit `question`. */
  onAskAI: (question: string) => void;
}

/** What-if simulator. Every prediction is read from the parsed GraphPayload; nothing is executed. */
export default function SimulateDiffModal({ graph, targetId, initialTab, initialCycle = 0, onClose, onFocusCycle, onSelect, onAskAI }: Props) {
  const [tab, setTab] = useState<Tab>(targetId ? initialTab : "cycle");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="ll-diff-title"
        className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl ring-1 ring-slate-200"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-slate-200 px-5 py-4">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-50 text-rose-600">
            <IconDiff size={16} />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="ll-diff-title" className="text-sm font-semibold text-slate-900">
              What-if simulator
            </h2>
            <p className="truncate text-xs text-slate-500">Predicted from the parsed dependency graph. No code is executed or modified.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" autoFocus className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
            <IconX size={16} />
          </button>
        </div>

        <div role="tablist" className="flex shrink-0 gap-1 border-b border-slate-200 px-5 pt-2 whitespace-nowrap">
          {(
            [
              ["symbol", "Symbol / Route Change", !targetId],
              ["cycle", `Cycle Breaker${graph.cycles.length ? ` (${graph.cycles.length})` : ""}`, false],
            ] as const
          ).map(([id, label, disabled]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              disabled={disabled}
              onClick={() => setTab(id)}
              title={disabled ? "Select a file first" : undefined}
              className={`-mb-px border-b-2 px-3 py-2 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-40 ${
                tab === id ? "border-sky-500 text-sky-700" : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === "symbol" && targetId ? (
          <SymbolTab graph={graph} targetId={targetId} onSelect={onSelect} />
        ) : (
          <CycleTab graph={graph} initialCycle={initialCycle} targetId={targetId} onFocusCycle={onFocusCycle} onSelect={onSelect} onAskAI={onAskAI} />
        )}
      </div>
    </div>
  );
}

function FileButton({ id, onSelect, className = "" }: { id: string; onSelect: (id: string) => void; className?: string }) {
  return (
    <button type="button" onClick={() => onSelect(id)} title={`Trace ${id}`} className={`min-w-0 truncate text-left font-mono hover:text-sky-700 hover:underline ${className}`}>
      {id}
    </button>
  );
}

function SymbolTab({ graph, targetId, onSelect }: { graph: GraphPayload; targetId: string; onSelect: (id: string) => void }) {
  const node = graph.nodes.find((n) => n.id === targetId);
  const symbols = node?.symbols ?? [];
  const [symbol, setSymbol] = useState<string | null>(null); // null = whole file
  const [kind, setKind] = useState<ChangeKind>("signature");
  const [copied, setCopied] = useState<"idle" | "ok" | "fail">("idle");
  const effectiveKind: ChangeKind = symbol !== null && kind === "delete" ? "signature" : kind;
  const change = CHANGES[effectiveKind];
  const result = useMemo(() => symbolImpact(graph, targetId, symbol), [graph, targetId, symbol]);
  const rows = [
    ...result.direct.map((d) => ({ id: d.id, depth: "L1" as const, verdict: change.direct, refs: d.symbols })),
    ...result.transitive.map((id) => ({ id, depth: "L2+" as const, verdict: change.transitive, refs: [] as string[] })),
  ];
  const counts = rows.reduce<Record<Verdict, number>>((acc, r) => ({ ...acc, [r.verdict]: acc[r.verdict] + 1 }), { break: 0, retest: 0, watch: 0 });
  const subject = symbol ? `\`${symbol}\` in \`${targetId}\`` : `\`${targetId}\``;

  const copy = async () => {
    const md = [
      `## Simulated change: ${change.label} ${subject}`,
      "",
      ...rows.map((r) => `- [ ] \`${r.id}\` (${r.depth}) — ${VERDICT[r.verdict].text}`),
      ...(rows.length === 0 ? ["- No file references it in the parsed graph."] : []),
      ...(result.notReferencing.length
        ? ["", `Import the file with no matched reference to ${symbol ? `\`${symbol}\`` : "it"} (verify manually): ${result.notReferencing.map((i) => `\`${i}\``).join(", ")}`]
        : []),
      "",
      "_Predicted by LegacyLens from parsed imports and symbol references; no code was executed._",
    ].join("\n");
    setCopied((await copyText(md)) ? "ok" : "fail");
    setTimeout(() => setCopied("idle"), 1_500);
  };

  return (
    <>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
        <section>
          <p className="mb-1.5 text-xs font-medium text-slate-600">
            Change in <code className="font-mono text-slate-900">{targetId}</code>
          </p>
          <div className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto" role="radiogroup" aria-label="Symbol to change">
            <button
              type="button"
              role="radio"
              aria-checked={symbol === null}
              onClick={() => setSymbol(null)}
              className={`whitespace-nowrap rounded-md border px-2 py-1 text-xs ${symbol === null ? "border-sky-400 bg-sky-50 text-sky-800" : "border-slate-200 text-slate-700 hover:bg-slate-50"}`}
            >
              Whole file
            </button>
            {symbols.map((s) => (
              <button
                key={s.name}
                type="button"
                role="radio"
                aria-checked={symbol === s.name}
                onClick={() => setSymbol(s.name)}
                title={`${s.kind} at line ${s.line}${s.exported ? "" : " (private)"}`}
                className={`flex max-w-full items-center gap-1 rounded-md border px-2 py-1 text-xs ${
                  symbol === s.name ? "border-sky-400 bg-sky-50 text-sky-800" : "border-slate-200 text-slate-700 hover:bg-slate-50"
                }`}
              >
                <span className="font-mono text-[10px] text-slate-600">{KIND_LABEL[s.kind]}</span>
                <span className="truncate font-mono">{s.name}</span>
              </button>
            ))}
          </div>
        </section>

        <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Kind of change">
          {(Object.keys(CHANGES) as ChangeKind[])
            .filter((k) => !(CHANGES[k].wholeFileOnly && symbol !== null))
            .map((k) => (
              <button
                key={k}
                type="button"
                role="radio"
                aria-checked={effectiveKind === k}
                onClick={() => setKind(k)}
                className={`whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                  effectiveKind === k ? "border-slate-800 bg-slate-800 text-white" : "border-slate-200 text-slate-600 hover:bg-slate-50"
                }`}
              >
                {CHANGES[k].label}
              </button>
            ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {(Object.keys(VERDICT) as Verdict[]).map((v) => (
            <span key={v} className={`rounded-md px-2 py-1 font-semibold ${VERDICT[v].className}`}>
              {counts[v]} {VERDICT[v].label}
            </span>
          ))}
          <span className="text-slate-500">
            {symbol ? `${result.direct.length} of ${result.direct.length + result.notReferencing.length} importers reference ${symbol}` : `${result.direct.length} importers`}
          </span>
        </div>

        {rows.length === 0 ? (
          <p className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
            No file references {symbol ? <code className="font-mono">{symbol}</code> : "this file"} in the parsed graph, so this change is contained.
          </p>
        ) : (
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200" aria-label="Predicted impact">
            {rows.map((r) => (
              <li key={r.id} className="flex items-center gap-2 px-3 py-2 text-xs">
                <span className={`w-14 shrink-0 rounded px-1.5 py-0.5 text-center text-[10px] font-bold ${VERDICT[r.verdict].className}`}>{VERDICT[r.verdict].label}</span>
                <FileButton id={r.id} onSelect={onSelect} className="flex-1 text-slate-800" />
                {r.refs.length > 0 && (
                  <span className="hidden max-w-[40%] truncate font-mono text-[10px] text-slate-500 sm:inline" title={r.refs.join(", ")}>
                    uses {r.refs.join(", ")}
                  </span>
                )}
                <span className={`shrink-0 font-mono text-[10px] ${r.depth === "L1" ? "text-orange-700" : "text-yellow-700"}`}>{r.depth}</span>
              </li>
            ))}
          </ul>
        )}

        {result.notReferencing.length > 0 && (
          <p className="text-[11px] text-slate-500">
            No matched reference to <code className="font-mono">{symbol}</code> (they import the file, but the parser found no use of
            this name; dynamic or namespace access cannot be ruled out):{" "}
            {result.notReferencing.map((id, i) => (
              <span key={id}>
                {i > 0 && ", "}
                <code className="font-mono text-slate-700">{id}</code>
              </span>
            ))}
          </p>
        )}
      </div>
      <div className="flex shrink-0 items-center justify-end gap-2 whitespace-nowrap border-t border-slate-200 bg-slate-50 px-5 py-3">
        <button type="button" onClick={copy} className="h-8 rounded-md border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-100">
          {copied === "ok" ? "Copied ✓" : copied === "fail" ? "Copy failed" : "Copy checklist (Markdown)"}
        </button>
      </div>
    </>
  );
}

function EdgeLine({ edge, onSelect }: { edge: CodeEdge; onSelect: (id: string) => void }) {
  return (
    <li className="px-3 py-2 text-xs">
      <div className="flex items-center gap-1.5">
        <FileButton id={edge.source} onSelect={onSelect} className="text-slate-800" />
        <span className="shrink-0 text-rose-500">→</span>
        <FileButton id={edge.target} onSelect={onSelect} className="text-slate-800" />
      </div>
      <p className="mt-0.5 text-[11px] text-slate-500">
        {edge.symbols?.length ? (
          <>
            Move <span className="font-mono text-slate-700">{edge.symbols.join(", ")}</span> into a module both files can import, or invert this import.
          </>
        ) : (
          "Whole-module import (no specific names matched): replace it with an explicit dependency or move the shared code."
        )}
      </p>
    </li>
  );
}

function CycleTab({
  graph,
  initialCycle,
  targetId,
  onFocusCycle,
  onSelect,
  onAskAI,
}: {
  graph: GraphPayload;
  initialCycle: number;
  targetId: string | null;
  onFocusCycle: (files: string[]) => void;
  onSelect: (id: string) => void;
  onAskAI: (question: string) => void;
}) {
  const preferred = targetId ? graph.cycles.findIndex((c) => c.nodes.includes(targetId)) : -1;
  const [index, setIndex] = useState(preferred >= 0 ? preferred : Math.min(initialCycle, Math.max(graph.cycles.length - 1, 0)));
  const cycle = graph.cycles[index];
  const path = useMemo(() => (cycle ? cyclePath(cycle, graph.edges) : []), [cycle, graph.edges]);
  const plan = useMemo(() => (cycle ? cycleBreakPlan(cycle, graph.edges) : null), [cycle, graph.edges]);
  const [patchFor, setPatchFor] = useState<number | null>(null);

  if (!cycle || !plan) {
    return (
      <div className="px-5 py-8 text-center text-xs text-slate-500">
        <IconCycle size={20} className="mx-auto mb-2 text-emerald-500" />
        No circular dependencies in the parsed graph. Every file can be refactored in dependency order.
      </div>
    );
  }

  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
      {graph.cycles.length > 1 && (
        <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Cycle">
          {graph.cycles.map((c, i) => (
            <button
              key={c.nodes.join("|")}
              type="button"
              role="radio"
              aria-checked={i === index}
              onClick={() => setIndex(i)}
              className={`whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                i === index ? "border-rose-400 bg-rose-50 text-rose-800" : "border-slate-200 text-slate-600 hover:bg-slate-50"
              }`}
            >
              Cycle {i + 1} · {c.nodes.length} files
            </button>
          ))}
        </div>
      )}

      <section>
        <h3 className="mb-1.5 text-xs font-semibold text-slate-800">
          Loop path <span className="font-normal text-slate-500">(shortest loop through {path[0]}; the cycle spans {cycle.nodes.length} files)</span>
        </h3>
        <ol className="flex flex-wrap items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 p-2.5" aria-label="Cycle path">
          {path.map((id, i) => (
            <li key={`${id}-${i}`} className="flex items-center gap-1">
              {i > 0 && <span className="text-rose-400">→</span>}
              <button type="button" onClick={() => onSelect(id)} className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] text-rose-800 ring-1 ring-rose-200 hover:ring-rose-400">
                {id}
              </button>
            </li>
          ))}
        </ol>
      </section>

      <section>
        {plan.singleCuts.length > 0 ? (
          <>
            <h3 className="mb-1.5 text-xs font-semibold text-slate-800">
              Decouple any one of these imports to break the loop{" "}
              <span className="font-normal text-slate-500">
                ({plan.singleCuts.length} of {plan.internalEdgeCount} imports inside the cycle; easiest first)
              </span>
            </h3>
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {plan.singleCuts.slice(0, 6).map((e) => (
                <EdgeLine key={`${e.source}->${e.target}`} edge={e} onSelect={onSelect} />
              ))}
            </ul>
          </>
        ) : (
          <>
            <h3 className="mb-1.5 text-xs font-semibold text-slate-800">
              No single import breaks this cycle. Decouple these {plan.cutSet.length} imports together{" "}
              <span className="font-normal text-slate-500">({plan.internalEdgeCount} imports inside the cycle)</span>
            </h3>
            <ol className="list-decimal divide-y divide-slate-100 rounded-lg border border-slate-200 pl-6">
              {plan.cutSet.map((e) => (
                <EdgeLine key={`${e.source}->${e.target}`} edge={e} onSelect={onSelect} />
              ))}
            </ol>
          </>
        )}
        {plan.singleCuts.length > 0 || plan.remainingCyclicFiles === 0 ? (
          <p className="mt-1.5 text-[11px] text-slate-400">
            Verified by re-running cycle detection on the parsed graph with {plan.singleCuts.length ? "the import" : "these imports"} removed.
          </p>
        ) : (
          <p className="mt-1.5 rounded-md bg-amber-50 px-2 py-1 text-[11px] text-amber-900" role="status">
            Partial plan: after these {plan.cutSet.length} cuts, {plan.remainingCyclicFiles} files are still in a cycle. Split the loop further before
            relying on this order.
          </p>
        )}
      </section>
      {patchFor === index && (
        <RefactorDiffPanel
          key={index}
          graph={graph}
          path={path}
          cuts={plan.singleCuts.length ? plan.singleCuts : plan.cutSet}
          cutsNeeded={plan.singleCuts.length ? 1 : plan.cutSet.length}
        />
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <button
          type="button"
          onClick={() => setPatchFor(index)}
          disabled={patchFor === index}
          title="Generate a unified diff that moves the shared definitions of one cut import into a new contracts module"
          className="flex h-8 items-center gap-1.5 whitespace-nowrap rounded-md border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          <IconDiff size={13} /> Generate Refactor Diff
        </button>
        <button
          type="button"
          onClick={() => onAskAI(breakCycleQuestion(path, plan.singleCuts.length ? plan.singleCuts : plan.cutSet))}
          title="Switch to Archaeologist AI and ask how to break this loop, citing the imports listed here"
          className="flex h-8 items-center gap-1.5 whitespace-nowrap rounded-md border border-violet-200 bg-violet-50 px-3 text-xs font-semibold text-violet-700 hover:bg-violet-100"
        >
          <IconSparkle size={13} /> Ask AI how to break cycle
        </button>
        <button
          type="button"
          onClick={() => onFocusCycle(cycle.nodes)}
          className="flex h-8 items-center gap-1.5 whitespace-nowrap rounded-md bg-rose-600 px-3 text-xs font-semibold text-white hover:bg-rose-700"
        >
          <IconCycle size={13} /> Focus cycle on graph
        </button>
      </div>
    </div>
  );
}

/** AI outcome: null while loading; `patch` only when the reply passed validation. */
type AiOutcome = { patch: string } | { reason: string } | null;

/**
 * Asks /api/ask for a unified diff and shows it only if it touches parsed files; otherwise (AI offline,
 * rate-limited, or an invalid reply) shows the deterministic template built from parsed source.
 */
/** `cutsNeeded`: 1 when any single import breaks the loop, otherwise the size of the cut set (all are needed). */
function RefactorDiffPanel({ graph, path, cuts, cutsNeeded }: { graph: GraphPayload; path: string[]; cuts: CodeEdge[]; cutsNeeded: number }) {
  const [verification, setVerification] = useState<PatchVerification | null>(null);
  const [verifying, setVerifying] = useState(false);
  const cycleFiles = useMemo(() => [...new Set(path)], [path]);
  const verifiableSources = useMemo(() => {
    const sources: Record<string, string> = {};
    for (const node of graph.nodes) {
      if (cycleFiles.includes(node.id) && node.source_preview) sources[node.id] = node.source_preview;
    }
    return sources;
  }, [graph.nodes, cycleFiles]);
  const plan = useMemo(() => planExtraction(graph, cuts, path), [graph, cuts, path]);
  const cut = plan?.cut ?? null;
  const newFile = useMemo(() => {
    const target = cut && graph.nodes.find((n) => n.id === cut.edge.target);
    return target ? contractsPath(target) : null;
  }, [cut, graph.nodes]);
  const template: TemplateResult | null = plan?.template ?? null;
  const [ai, setAi] = useState<AiOutcome>(null);
  const [preferTemplate, setPreferTemplate] = useState(false);
  const [copied, setCopied] = useState<"idle" | "ok" | "fail">("idle");

  useEffect(() => {
    if (!cut || !newFile) return;
    let cancelled = false;
    askArchaeologist({ question: refactorDiffQuestion(path, cut.edge, cut.names, newFile), graph, selected_node_id: null, impact_report: null })
      .then((res) => {
        if (cancelled) return;
        if (!res.available) setAi({ reason: "No AI key is configured, so this is the deterministic template." });
        else if (res.fallback || res.error) setAi({ reason: "The AI is rate-limited or unavailable right now, so this is the deterministic template." });
        else {
          const check = validateAiPatch(res.answer, graph, newFile);
          setAi(check.ok ? { patch: check.patch } : { reason: `${check.reason} Showing the deterministic template instead.` });
        }
      })
      .catch(() => !cancelled && setAi({ reason: "The AI request failed, so this is the deterministic template." }));
    return () => {
      cancelled = true;
    };
  }, [cut, newFile, graph, path]);

  if (!cut) {
    return (
      <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" role="status">
        None of the cut imports references named definitions, so there is nothing to extract into a shared module.
      </p>
    );
  }
  if (ai === null) {
    return (
      <p className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600" role="status">
        <IconSpinner size={13} className="text-sky-500" /> Generating a refactor diff…
      </p>
    );
  }
  const aiPatch = "patch" in ai ? ai.patch : null;
  const source: "ai" | "template" = aiPatch && !preferTemplate ? "ai" : "template";
  if (source === "template" && !template?.ok) {
    return (
      <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" role="status">
        {"reason" in ai ? `${ai.reason} ` : ""}
        {template && !template.ok ? template.reason : ""}
      </p>
    );
  }
  const patch = source === "ai" ? aiPatch! : (template as Extract<TemplateResult, { ok: true }>).patch;
  const notes = [
    ...(cutsNeeded > 1
      ? [`This patch removes 1 of the ${cutsNeeded} imports the plan cuts together, so the loop remains until the others are decoupled too.`]
      : []),
    ...(source === "ai"
      ? ["AI draft: its file paths and every removed or context line were checked against the parsed source. Added lines are AI-written; review them and run git apply --check."]
      : (template as Extract<TemplateResult, { ok: true }>).notes),
  ];
  const reason = source === "template" && "reason" in ai ? ai.reason : null;

  const copy = async () => {
    const ok = await copyText(patch);
    setCopied(ok ? "ok" : "fail");
    setTimeout(() => setCopied("idle"), 1_600);
  };

  /** Apply the patch in a backend sandbox, re-parse the files, and re-check the cycle. */
  const runVerify = async () => {
    if (Object.keys(verifiableSources).length < 2) {
      setVerification({
        verified: false,
        message: "Source preview is needed for the cycle files before this patch can be checked.",
        remaining_cycle: [],
        applied_files: [],
        new_files: [],
      });
      return;
    }
    setVerifying(true);
    try {
      setVerification(await verifyPatch({ sources: verifiableSources, patch, cycle_nodes: cycleFiles }));
    } catch {
      setVerification({
        verified: false,
        message: "The verification request failed. Check that the backend is running.",
        remaining_cycle: [],
        applied_files: [],
        new_files: [],
      });
    } finally {
      setVerifying(false);
    }
  };

  return (
    <section aria-label="Refactor diff" className="space-y-1.5">
      <div className="flex items-center gap-2">
        <h3 className="text-xs font-semibold text-slate-800">Refactor diff</h3>
        <span
          data-patch-source={source}
          className={`rounded px-1.5 py-px text-[10px] font-semibold uppercase ${source === "ai" ? "bg-violet-50 text-violet-700" : "bg-slate-100 text-slate-600"}`}
        >
          {source === "ai" ? "AI draft" : "Template from parsed source"}
        </span>
        <span className="ml-auto flex items-center gap-2">
          {aiPatch && template?.ok && (
            <button type="button" onClick={() => setPreferTemplate((p) => !p)} className="text-[11px] text-slate-500 underline hover:text-slate-800">
              {preferTemplate ? "Show AI draft" : "Show template"}
            </button>
          )}
          <button
            type="button"
            onClick={() => void runVerify()}
            disabled={verifying}
            title="Apply this patch in a temporary directory, re-parse the files and re-check the cycle"
            className="h-7 whitespace-nowrap rounded-md border border-emerald-200 bg-emerald-50 px-2.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100 disabled:opacity-60"
          >
            {verifying ? "Checking…" : "Verify cycle"}
          </button>
          <button
            type="button"
            onClick={() => void copy()}
            className="h-7 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
          >
            {copied === "ok" ? "Copied ✓" : copied === "fail" ? "Copy failed" : "Copy Patch"}
          </button>
        </span>
      </div>
      {reason && <p className="text-[11px] text-amber-800">{reason}</p>}
      {verification && (
        <div
          role="status"
          className={`rounded-lg border px-3 py-2 text-[11px] ${
            verification.verified
              ? "border-emerald-200 bg-emerald-50 text-emerald-900"
              : "border-amber-200 bg-amber-50 text-amber-900"
          }`}
        >
          <p className="font-semibold">
            {verification.verified ? "✅ Verified: cycle broken" : "⚠️ Unverified: cycle may persist"}
          </p>
          <p className="mt-0.5">{verification.message}</p>
          {verification.remaining_cycle.length > 0 && (
            <p className="mt-1 font-mono text-[10px]">Still linked: {verification.remaining_cycle.join(" ↔ ")}</p>
          )}
          <p className="mt-1 text-[10px] opacity-80">Static check only: the patch is not executed.</p>
        </div>
      )}
      <pre className="max-h-64 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-2 font-mono text-[11px] leading-snug" aria-label="Unified diff">
        {patch.split("\n").map((line, i) => (
          <span
            key={i}
            className={`block whitespace-pre ${
              line.startsWith("+") && !line.startsWith("+++")
                ? "bg-emerald-50 text-emerald-800"
                : line.startsWith("-") && !line.startsWith("---")
                  ? "bg-rose-50 text-rose-800"
                  : line.startsWith("@@")
                    ? "text-sky-700"
                    : "text-slate-600"
            }`}
          >
            {line || " "}
          </span>
        ))}
      </pre>
      <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-slate-500">
        {notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </section>
  );
}