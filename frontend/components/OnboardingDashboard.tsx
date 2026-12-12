"use client";

import { useEffect, useState } from "react";
import { fetchOnboarding, type OnboardingSummary } from "../lib/api";
import type { GraphPayload } from "../lib/types";
import { IconCycle, IconRadar, IconSpinner, IconX } from "./icons";

interface ViewProps {
  summary: OnboardingSummary;
  onSelectFile: (path: string) => void;
  onBreakCycle: (files: string[]) => void;
}

/** Pure view: the test renders this with mock data. */
export function OnboardingView({ summary, onSelectFile, onBreakCycle }: ViewProps) {
  return (
    <div className="space-y-4" data-testid="onboarding-view">
      <section aria-labelledby="start-risks">
        <h3 id="start-risks" className="text-xs font-semibold text-slate-800">Top risks</h3>
        <p className="text-[11px] text-slate-500">Highest blast radius first. A file without tests is riskier.</p>
        <ul className="mt-1.5 space-y-1" data-testid="onboarding-risks">
          {summary.riskiest.map((row) => (
            <li key={row.path} className="flex items-center gap-2 rounded-md border border-slate-200 px-2 py-1.5">
              <button type="button" onClick={() => onSelectFile(row.path)} className="min-w-0 flex-1 truncate text-left font-mono text-[11px] text-sky-700 hover:underline">
                {row.path}
              </button>
              {!row.is_test && <span className="shrink-0 rounded bg-amber-50 px-1.5 py-px text-[10px] font-semibold text-amber-700" title="No test file found for this file">no tests</span>}
              <span className="shrink-0 text-[10px] text-slate-500">{row.direct} direct · {row.transitive} indirect</span>
              <span className="shrink-0 rounded-full bg-rose-50 px-2 py-0.5 text-[10px] font-semibold text-rose-700">{row.risk_score}/100</span>
            </li>
          ))}
          {summary.riskiest.length === 0 && <li className="text-[11px] text-slate-500">No files to rank.</li>}
        </ul>
      </section>

      <section aria-labelledby="start-cycles">
        <h3 id="start-cycles" className="text-xs font-semibold text-slate-800">Active cycles</h3>
        <p className="text-[11px] text-slate-500">Circular imports in the current graph.</p>
        <ul className="mt-1.5 space-y-1" data-testid="onboarding-cycles">
          {summary.cycles.map((cycle, index) => (
            <li key={cycle.files.join(">")} className="rounded-md border border-slate-200 px-2 py-1.5">
              <div className="flex items-center gap-2">
                <p className="min-w-0 flex-1 truncate font-mono text-[11px] text-slate-700">{cycle.files.join(" ⇄ ")}</p>
                <button type="button" onClick={() => onBreakCycle(cycle.files)} className="shrink-0 rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-[10px] font-semibold text-sky-700 hover:bg-sky-100" aria-label={`Break cycle ${index + 1}`}>
                  Break Cycle
                </button>
              </div>
              <p className="mt-0.5 text-[10px] text-slate-500">{cycle.description}</p>
            </li>
          ))}
          {summary.cycles.length === 0 && <li className="text-[11px] text-emerald-700">No cycles. The graph is acyclic.</li>}
        </ul>
      </section>

      <section aria-labelledby="start-entry">
        <h3 id="start-entry" className="text-xs font-semibold text-slate-800">Entry points</h3>
        <p className="text-[11px] text-slate-500">Files that many other files import. Start reading here.</p>
        <ul className="mt-1.5 space-y-1" data-testid="onboarding-entry">
          {summary.entry_points.map((row) => (
            <li key={row.path} className="flex items-center gap-2 rounded-md border border-slate-200 px-2 py-1.5">
              <button type="button" onClick={() => onSelectFile(row.path)} className="min-w-0 flex-1 truncate text-left font-mono text-[11px] text-sky-700 hover:underline">
                {row.path}
              </button>
              <span className="shrink-0 text-[10px] text-slate-500">Imported by {row.imported_by} files · {row.symbols} symbols</span>
            </li>
          ))}
          {summary.entry_points.length === 0 && <li className="text-[11px] text-slate-500">No import hubs found.</li>}
        </ul>
      </section>

      <p className="text-[10px] text-slate-400">{summary.note ?? "Heuristic from the parsed graph."} {summary.files} files.</p>
    </div>
  );
}

/** Modal shell: fetch once when it opens, then hand the data to the pure view. */
export default function OnboardingDashboard({ graph, onClose, onSelectFile, onBreakCycle }: {
  graph: GraphPayload | null;
  onClose: () => void;
  onSelectFile: (path: string) => void;
  onBreakCycle: (files: string[]) => void;
}) {
  const [summary, setSummary] = useState<OnboardingSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    fetchOnboarding(graph)
      .then((data) => alive && setSummary(data))
      .catch(() => alive && setError("Could not build the onboarding summary. Check that the backend is running."));
    return () => {
      alive = false;
    };
  }, [graph]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/40 p-3 md:p-8" role="dialog" aria-modal="true" aria-labelledby="start-here-title" onClick={onClose}>
      <div className="max-h-full w-full max-w-2xl overflow-auto rounded-xl bg-white p-4 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center gap-2">
          <IconRadar size={16} className="text-sky-600" />
          <h2 id="start-here-title" className="text-sm font-semibold text-slate-900">Start here</h2>
          <button type="button" onClick={onClose} className="ml-auto rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label="Close Start Here">
            <IconX size={14} />
          </button>
        </div>
        {error && <p className="rounded-md border border-rose-200 bg-rose-50 px-2 py-1.5 text-xs text-rose-800">{error}</p>}
        {!summary && !error && <p className="flex items-center gap-2 text-xs text-slate-600"><IconSpinner size={13} className="text-sky-500" /> Reading the graph…</p>}
        {summary && <OnboardingView summary={summary} onSelectFile={onSelectFile} onBreakCycle={onBreakCycle} />}
        <p className="mt-3 flex items-center gap-1 text-[10px] text-slate-400"><IconCycle size={11} /> Click a file to select it on the graph.</p>
      </div>
    </div>
  );
}
