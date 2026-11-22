"use client";

import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { GraphPayload, SymbolKind } from "@/lib/types";
import { IconFile, IconSearch } from "./icons";

export type FinderPick = { type: "file"; id: string } | { type: "symbol"; id: string; name: string };

interface Item {
  key: string;
  type: "file" | "symbol";
  id: string; // file id
  name: string; // symbol name, or file label
  detail: string; // file path
  kind?: SymbolKind;
  line?: number;
  haystack: string;
}

const MAX_RESULTS = 60;

/** Lower is better; null = no match. Prefix > word start > substring > subsequence (fuzzy). */
function score(item: Item, q: string): number | null {
  const name = item.name.toLowerCase();
  if (name === q) return 0;
  if (name.startsWith(q)) return 1;
  if (new RegExp(`(^|[^a-z0-9])${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(name)) return 2;
  if (name.includes(q)) return 3;
  if (item.haystack.includes(q)) return 4;
  let i = 0;
  for (const ch of name) if (ch === q[i]) i++;
  return i === q.length ? 5 : null;
}

const KIND_LABEL: Record<SymbolKind, string> = {
  function: "fn",
  class: "class",
  interface: "iface",
  type: "type",
  enum: "enum",
  constant: "const",
  variable: "var",
  route: "route",
};

export default function QuickFinder({ graph, onPick, onClose }: { graph: GraphPayload; onPick: (pick: FinderPick) => void; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const list = useRef<HTMLUListElement>(null);

  const items = useMemo<Item[]>(() => {
    const out: Item[] = [];
    for (const n of graph.nodes) {
      out.push({ key: `f:${n.id}`, type: "file", id: n.id, name: n.label, detail: n.path, haystack: n.path.toLowerCase() });
      for (const s of n.symbols ?? []) {
        out.push({
          key: `s:${n.id}:${s.name}`,
          type: "symbol",
          id: n.id,
          name: s.name,
          detail: n.path,
          kind: s.kind,
          line: s.line,
          haystack: `${s.name} ${n.path}`.toLowerCase(),
        });
      }
    }
    return out;
  }, [graph]);

  const q = query.trim().toLowerCase();
  const results = useMemo(() => {
    if (!q) return items.filter((i) => i.type === "file").slice(0, MAX_RESULTS);
    return items
      .map((item) => ({ item, s: score(item, q) }))
      .filter((r): r is { item: Item; s: number } => r.s !== null)
      .sort((a, b) => a.s - b.s || (a.item.type === b.item.type ? 0 : a.item.type === "file" ? -1 : 1) || a.item.name.localeCompare(b.item.name))
      .slice(0, MAX_RESULTS)
      .map((r) => r.item);
  }, [items, q]);
  const symbolCount = items.length - graph.nodes.length;
  const current = Math.min(active, Math.max(results.length - 1, 0));

  const choose = (item: Item | undefined) => {
    if (!item) return;
    onPick(item.type === "file" ? { type: "file", id: item.id } : { type: "symbol", id: item.id, name: item.name });
    onClose();
  };

  const move = (delta: number) => {
    const next = Math.max(0, Math.min(results.length - 1, current + delta));
    setActive(next);
    list.current?.querySelector<HTMLElement>(`[data-index="${next}"]`)?.scrollIntoView({ block: "nearest" });
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      move(1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      move(-1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(results[current]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/40 p-4 pt-[12vh]" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Find file or symbol"
        className="flex max-h-[70vh] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <label className="flex h-12 shrink-0 items-center gap-2 border-b border-slate-200 px-4">
          <IconSearch size={16} className="shrink-0 text-slate-400" />
          <span className="sr-only">Search files and symbols</span>
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
            placeholder={`Search ${graph.nodes.length} files and ${symbolCount} symbols…`}
            className="h-full min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-400"
            role="combobox"
            aria-expanded="true"
            aria-controls="ll-finder-results"
            aria-activedescendant={results[current] ? `ll-finder-${current}` : undefined}
          />
          <kbd className="shrink-0 rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">Esc</kbd>
        </label>
        <ul ref={list} id="ll-finder-results" role="listbox" className="min-h-0 flex-1 overflow-y-auto py-1">
          {results.length === 0 && <li className="px-4 py-6 text-center text-xs text-slate-400">No file or symbol matches “{query}”.</li>}
          {results.map((item, i) => (
            // Options are not separately focusable: the combobox input owns keyboard navigation.
            <li
              key={item.key}
              id={`ll-finder-${i}`}
              data-index={i}
              role="option"
              aria-selected={i === current}
              onMouseEnter={() => setActive(i)}
              onClick={() => choose(item)}
              className={`flex w-full cursor-pointer items-center gap-2.5 px-4 py-2 text-left text-xs ${i === current ? "bg-sky-50" : ""}`}
            >
                {item.type === "file" ? (
                  <IconFile size={14} className="shrink-0 text-slate-400" />
                ) : (
                  <span className="w-11 shrink-0 rounded bg-slate-100 px-1 py-px text-center font-mono text-[10px] text-slate-600">
                    {(item.kind && KIND_LABEL[item.kind]) || "sym"}
                  </span>
                )}
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-mono font-medium text-slate-900">{item.name}</span>
                  <span className="block truncate font-mono text-[10px] text-slate-500">{item.detail}</span>
                </span>
                {item.line !== undefined && <span className="shrink-0 font-mono text-[10px] text-sky-700">L{item.line}</span>}
            </li>
          ))}
        </ul>
        <div className="flex shrink-0 items-center gap-3 border-t border-slate-200 bg-slate-50 px-4 py-1.5 text-[10px] text-slate-500 whitespace-nowrap">
          <span>↑↓ navigate</span>
          <span>↵ select + trace blast radius</span>
          <span className="ml-auto">
            <kbd className="font-mono">/</kbd> or <kbd className="font-mono">Ctrl K</kbd>
          </span>
        </div>
      </div>
    </div>
  );
}
