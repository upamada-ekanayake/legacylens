"use client";

import { useState } from "react";
import { copyText } from "@/lib/clipboard";
import { buildManifest, buildSarif, downloadJson, safeFileName } from "@/lib/exporters";
import { buildMermaid } from "@/lib/mermaid";
import { buildMarkdownReport } from "@/lib/report";
import type { GraphPayload, ImpactReport } from "@/lib/types";
import { IconChevronDown, IconDownload } from "./icons";

export function exportSarif(graph: GraphPayload, impact: ImpactReport | null) {
  downloadJson(`${safeFileName(`${graph.repo_name}-${impact?.target_id ?? "graph"}`)}.sarif`, buildSarif(graph, impact));
}

export function exportManifest(graph: GraphPayload, impact: ImpactReport | null) {
  downloadJson(
    `${safeFileName(`${graph.repo_name}-${impact?.target_id ?? "graph"}`)}-manifest.json`,
    buildManifest(graph, impact),
  );
}

export function copyMarkdownReport(graph: GraphPayload, impact: ImpactReport | null): Promise<boolean> {
  return copyText(buildMarkdownReport(graph, impact));
}

/** Copy a ```mermaid flowchart of the parsed graph (renders natively in GitHub PRs, issues and READMEs). */
export function copyMermaidDiagram(graph: GraphPayload, impact: ImpactReport | null): Promise<boolean> {
  return copyText(buildMermaid(graph, impact));
}

/** "idle" -> "copied" | "failed" for ~1.6s after a copy attempt. */
export function useCopyFeedback() {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const run = async (fn: () => Promise<boolean>) => {
    const ok = await fn();
    setState(ok ? "copied" : "failed");
    setTimeout(() => setState("idle"), 1_600);
  };
  return [state, run] as const;
}

/** Compact header dropdown. Opens downward; the header row is never overflow-clipped. */
export default function ExportMenu({ graph, impact }: { graph: GraphPayload | null; impact: ImpactReport | null }) {
  const [open, setOpen] = useState(false);
  const [copyState, runCopy] = useCopyFeedback();
  const run = (fn: typeof exportSarif) => {
    if (graph) fn(graph, impact);
    setOpen(false);
  };
  const [copied, setCopied] = useState<"report" | "diagram">("report");
  const copy = (what: "report" | "diagram") => {
    if (!graph) return;
    setOpen(false);
    setCopied(what);
    void runCopy(() => (what === "report" ? copyMarkdownReport(graph, impact) : copyMermaidDiagram(graph, impact)));
  };
  return (
    <div className="relative shrink-0">
      <button
        type="button"
        disabled={!graph}
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex h-7 items-center gap-1.5 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        title={graph ? "Export SARIF, JSON, or copy a Markdown report / Mermaid diagram" : "Analyze a codebase first"}
      >
        <IconDownload size={13} />
        <span className="hidden sm:inline">
          {copyState === "copied" ? `${copied === "report" ? "Report" : "Diagram"} copied ✓` : copyState === "failed" ? "Copy failed" : "Export"}
        </span>
        <IconChevronDown size={12} />
      </button>
      {open && (
        <>
          <button type="button" aria-label="Close menu" className="fixed inset-0 z-30 cursor-default" onClick={() => setOpen(false)} />
          <div className="absolute right-0 top-full z-40 mt-1 w-64 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 text-xs shadow-lg">
            <button type="button" onClick={() => copy("report")} className="block w-full px-3 py-2 text-left hover:bg-slate-50">
              <span className="block font-medium text-slate-800">Copy Markdown report</span>
              <span className="block text-[11px] text-slate-500">Paste into a PR description or issue</span>
            </button>
            <button type="button" onClick={() => copy("diagram")} className="block w-full px-3 py-2 text-left hover:bg-slate-50">
              <span className="block font-medium text-slate-800">Copy Mermaid diagram</span>
              <span className="block text-[11px] text-slate-500">GitHub-native flowchart, grouped by folder</span>
            </button>
            <button type="button" onClick={() => run(exportSarif)} className="block w-full px-3 py-2 text-left hover:bg-slate-50">
              <span className="block font-medium text-slate-800">SARIF 2.1.0 (.sarif)</span>
              <span className="block text-[11px] text-slate-500">For GitHub code scanning &amp; IDEs</span>
            </button>
            <button type="button" onClick={() => run(exportManifest)} className="block w-full px-3 py-2 text-left hover:bg-slate-50">
              <span className="block font-medium text-slate-800">Blast manifest (.json)</span>
              <span className="block text-[11px] text-slate-500">Impact report, cycles and totals</span>
            </button>
          </div>
        </>
      )}
    </div>
  );
}
