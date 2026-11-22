"use client";

import { useEffect, useRef } from "react";
import type { CodeNode } from "@/lib/types";
import { IconChevronDown } from "./icons";

interface Props {
  node: CodeNode;
  open: boolean;
  onToggle: () => void;
  /** 1-based source line to highlight (from a symbol badge or AI citation). */
  highlightLine: number | null;
  /** Changes on every focus request so re-clicking the same symbol scrolls again. */
  focusSeq: number;
}

/** Read-only, line-numbered view of the verbatim source lines the backend analyzed. */
export default function SourcePreview({ node, open, onToggle, highlightLine, focusSeq }: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const preview = node.source_preview;
  const lines = preview != null ? preview.split("\n") : [];
  const gutter = String(Math.max(lines.length, 1)).length;
  const highlightInRange = highlightLine !== null && highlightLine >= 1 && highlightLine <= lines.length;

  useEffect(() => {
    if (!open || !highlightInRange || !scroller.current) return;
    // bring the viewer itself into the inspector's visible area, then the line into the viewer's
    scroller.current.closest("section")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const row = scroller.current.querySelector<HTMLElement>(`[data-line="${highlightLine}"]`);
    if (row) scroller.current.scrollTo({ top: Math.max(0, row.offsetTop - scroller.current.clientHeight / 3), behavior: "smooth" });
  }, [open, highlightLine, highlightInRange, focusSeq]);

  return (
    <section className="overflow-hidden rounded-lg border border-slate-200">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center gap-2 whitespace-nowrap bg-slate-50 px-3 py-2 text-left text-xs font-semibold text-slate-800 hover:bg-slate-100"
      >
        <IconChevronDown size={13} className={`shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
        Source preview
        <span className="ml-auto font-mono text-[10px] font-normal text-slate-400">
          {preview == null
            ? "not available"
            : `${lines.length}${node.source_preview_truncated ? ` of ${node.lines ?? "?"}` : ""} lines${highlightInRange ? ` · L${highlightLine}` : ""}`}
        </span>
      </button>
      {open &&
        (preview == null ? (
          <p className="border-t border-slate-200 px-3 py-2 text-xs text-slate-500">
            No preview for this file (graph preview budget reached, or the graph was built without source).
          </p>
        ) : (
          <>
            <div ref={scroller} className="relative max-h-80 overflow-auto border-t border-slate-200 bg-[#0b1120] py-1" role="region" aria-label={`Source of ${node.path}`}>
              <pre className="min-w-max font-mono text-[11px] leading-[18px] text-[#e2e8f0]">
                {lines.map((text, i) => {
                  const n = i + 1;
                  const hit = n === highlightLine;
                  return (
                    <div key={n} data-line={n} className={`flex pr-4 ${hit ? "bg-amber-400/20 ring-1 ring-inset ring-amber-400/60" : ""}`}>
                      <span
                        className={`sticky left-0 shrink-0 select-none bg-[#0b1120] pl-3 pr-3 text-right ${hit ? "text-[#fcd34d]" : "text-slate-500"}`}
                        style={{ width: `${gutter + 2.5}ch` }}
                      >
                        {n}
                      </span>
                      <code className="whitespace-pre">{text || " "}</code>
                    </div>
                  );
                })}
              </pre>
            </div>
            {node.source_preview_truncated && (
              <p className="border-t border-slate-200 px-3 py-1.5 text-[10px] text-slate-400">
                Preview truncated (first {lines.length} lines; very long lines are cut).
              </p>
            )}
          </>
        ))}
    </section>
  );
}
