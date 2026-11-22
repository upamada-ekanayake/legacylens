"use client";

import { useEffect, useMemo, useState } from "react";
import type { GraphPayload, ImpactReport } from "@/lib/types";
import { IconCycle, IconDiff, IconX } from "./icons";

type ChangeKind = "signature" | "remove" | "behavior" | "delete";

const CHANGES: Record<ChangeKind, { label: string; hint: string; direct: Verdict; transitive: Verdict }> = {
  signature: {
    label: "Change a function signature",
    hint: "Parameters or return type of an exported function change.",
    direct: "break",
    transitive: "retest",
  },
  remove: {
    label: "Remove / rename an export",
    hint: "A class, function or constant that others import disappears.",
    direct: "break",
    transitive: "retest",
  },
  behavior: {
    label: "Internal behavior change",
    hint: "Same public API, different runtime behavior.",
    direct: "retest",
    transitive: "watch",
  },
  delete: {
    label: "Delete the file",
    hint: "Every import of this file stops resolving.",
    direct: "break",
    transitive: "break",
  },
};

type Verdict = "break" | "retest" | "watch";

const VERDICT_STYLE: Record<Verdict, { label: string; className: string; text: string }> = {
  break: { label: "BREAKS", className: "bg-rose-100 text-rose-700", text: "will fail to import or call" },
  retest: { label: "RE-TEST", className: "bg-orange-100 text-orange-700", text: "needs re-testing" },
  watch: { label: "WATCH", className: "bg-yellow-100 text-yellow-800", text: "may change behavior" },
};

interface Props {
  open: boolean;
  onClose: () => void;
  graph: GraphPayload;
  impact: ImpactReport;
}

export default function SimulateDiffModal({ open, onClose, graph, impact }: Props) {
  const [kind, setKind] = useState<ChangeKind>("signature");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const change = CHANGES[kind];
  const cycles = useMemo(
    () => graph.cycles.filter((c) => c.nodes.includes(impact.target_id)),
    [graph.cycles, impact.target_id],
  );
  const rows = useMemo(
    () => [
      ...impact.direct_impacts.map((id) => ({ id, depth: "L1" as const, verdict: change.direct })),
      ...impact.transitive_impacts.map((id) => ({ id, depth: "L2+" as const, verdict: change.transitive })),
    ],
    [impact, change],
  );
  const counts = rows.reduce<Record<Verdict, number>>(
    (acc, r) => ({ ...acc, [r.verdict]: acc[r.verdict] + 1 }),
    { break: 0, retest: 0, watch: 0 },
  );

  if (!open) return null;

  const checklist = [
    `## Simulated change: ${change.label}`,
    `Target: \`${impact.target_id}\` (risk ${impact.risk_score}/100)`,
    "",
    ...rows.map((r) => `- [ ] \`${r.id}\` (${r.depth}) — ${VERDICT_STYLE[r.verdict].text}`),
    ...(rows.length === 0 ? ["- No dependents found in parsed imports."] : []),
    ...cycles.map((c) => `- [ ] Coordinate edits across cycle: ${c.nodes.join(" <-> ")}`),
    "",
    "_Predicted by LegacyLens from the parsed import graph; no code was executed._",
  ].join("\n");

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(checklist);
      setCopied(true);
      setTimeout(() => setCopied(false), 1_500);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="ll-diff-title"
        className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-slate-200 px-5 py-4">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-50 text-rose-600">
            <IconDiff size={16} />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="ll-diff-title" className="text-sm font-semibold text-slate-900">
              Simulate breaking diff
            </h2>
            <p className="truncate font-mono text-xs text-slate-500" title={impact.target_id}>
              {impact.target_id}
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" autoFocus className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
            <IconX size={16} />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <fieldset className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <legend className="mb-2 text-xs font-medium text-slate-600">What kind of change?</legend>
            {(Object.keys(CHANGES) as ChangeKind[]).map((k) => (
              <label
                key={k}
                className={`cursor-pointer rounded-lg border p-2.5 text-xs ${
                  k === kind ? "border-sky-400 bg-sky-50 ring-1 ring-sky-200" : "border-slate-200 hover:bg-slate-50"
                }`}
              >
                <input type="radio" name="ll-change" value={k} checked={k === kind} onChange={() => setKind(k)} className="sr-only" />
                <span className="block font-semibold text-slate-800">{CHANGES[k].label}</span>
                <span className="block text-slate-500">{CHANGES[k].hint}</span>
              </label>
            ))}
          </fieldset>

          <div className="flex flex-wrap gap-2 text-xs">
            {(Object.keys(VERDICT_STYLE) as Verdict[]).map((v) => (
              <span key={v} className={`rounded-md px-2 py-1 font-semibold ${VERDICT_STYLE[v].className}`}>
                {counts[v]} {VERDICT_STYLE[v].label}
              </span>
            ))}
          </div>

          {cycles.map((c) => (
            <div key={c.nodes.join("|")} className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-800">
              <IconCycle size={14} className="mt-px shrink-0" />
              <span>
                <b>Cycle:</b> {c.description}. Edits may need to land together.
              </span>
            </div>
          ))}

          {rows.length === 0 ? (
            <p className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
              No files import <code className="font-mono">{impact.target_id}</code> in the parsed graph, so this change is contained.
            </p>
          ) : (
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {rows.map((r) => (
                <li key={r.id} className="flex items-center gap-2 px-3 py-2 text-xs">
                  <span className={`w-14 shrink-0 rounded px-1.5 py-0.5 text-center text-[10px] font-bold ${VERDICT_STYLE[r.verdict].className}`}>
                    {VERDICT_STYLE[r.verdict].label}
                  </span>
                  <code className="min-w-0 flex-1 truncate font-mono text-slate-800" title={r.id}>
                    {r.id}
                  </code>
                  <span className={`shrink-0 font-mono text-[10px] ${r.depth === "L1" ? "text-orange-600" : "text-yellow-600"}`}>{r.depth}</span>
                </li>
              ))}
            </ul>
          )}
          <p className="text-[11px] text-slate-400">Predicted from the parsed import graph. No code is executed or modified.</p>
        </div>

        <div className="flex shrink-0 items-center justify-end gap-2 border-t border-slate-200 bg-slate-50 px-5 py-3 whitespace-nowrap">
          <button type="button" onClick={copy} className="h-8 rounded-md border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-100">
            {copied ? "Copied ✓" : "Copy checklist (Markdown)"}
          </button>
          <button type="button" onClick={onClose} className="h-8 rounded-md bg-slate-900 px-3 text-xs font-medium text-white hover:bg-slate-700">
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
