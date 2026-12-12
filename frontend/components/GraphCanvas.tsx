"use client";

import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import {
  NODE_H,
  NODE_W,
  bestOrientation,
  cycleGroups,
  impactRoles,
  layoutDag,
  layoutRadial,
  type Bounds,
  type LayoutMode,
  type Point,
} from "@/lib/graphLayout";
import { HEALTH_WEIGHTS, bridgeEdges, type ArchitectureHealth, type Hotspot } from "@/lib/graphAlgo";
import type { CodeNode, GraphPayload, ImpactReport, ImpactRole, RiskLevel } from "@/lib/types";
import { IconBridge, IconCycle, IconFilter, IconFit, IconFlame, IconMinus, IconPlus, IconSearch, IconSpinner, IconX } from "./icons";

export interface GraphFilters {
  showDirect: boolean;
  showTransitive: boolean;
  highlightCycles: boolean;
  dimUnaffected: boolean;
  query: string;
  /** Emphasize cross-language `calls` edges (TS/JS client ⇄ Python route). */
  highlightBridges: boolean;
}

export const DEFAULT_FILTERS: GraphFilters = {
  showDirect: true,
  showTransitive: true,
  highlightCycles: true,
  dimUnaffected: true,
  query: "",
  highlightBridges: false,
};

export const ROLE_COLORS = {
  seed: "#0284c7",
  direct: "#f97316",
  transitive: "#eab308",
  cycle: "#e11d48",
  bridge: "#8b5cf6",
  none: "#cbd5e1",
} as const;

export const RISK_COLORS: Record<RiskLevel, string> = {
  high: "#e11d48",
  medium: "#f59e0b",
  low: "#10b981",
};

interface View {
  x: number;
  y: number;
  k: number;
}

const MIN_K = 0.15;
const MAX_K = 2.5;
const clampK = (k: number) => Math.min(MAX_K, Math.max(MIN_K, k));

function fitView(bounds: Bounds, size: { w: number; h: number }): View {
  const pad = 48;
  const bw = bounds.maxX - bounds.minX;
  const bh = bounds.maxY - bounds.minY;
  const k = clampK(Math.min((size.w - pad * 2) / Math.max(bw, 1), (size.h - pad * 2) / Math.max(bh, 1), 1.25));
  return {
    k,
    x: (size.w - bw * k) / 2 - bounds.minX * k,
    y: (size.h - bh * k) / 2 - bounds.minY * k,
  };
}

const truncate = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
const truncateStart = (s: string, n: number) => (s.length > n ? `…${s.slice(s.length - n + 1)}` : s);
const dirOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ".");

interface EdgeGeometry {
  d: string;
}

function boundaryPoint(from: Point, to: Point): { x: number; y: number } {
  const cx = from.x + NODE_W / 2;
  const cy = from.y + NODE_H / 2;
  const dx = to.x + NODE_W / 2 - cx;
  const dy = to.y + NODE_H / 2 - cy;
  if (dx === 0 && dy === 0) return { x: cx, y: cy };
  const scale = 1 / Math.max(Math.abs(dx) / (NODE_W / 2), Math.abs(dy) / (NODE_H / 2));
  return { x: cx + dx * scale, y: cy + dy * scale };
}

function edgeGeometry(s: Point, t: Point, hasReverse: boolean, selfLoop: boolean): EdgeGeometry {
  if (selfLoop) {
    const x = s.x + NODE_W;
    return { d: `M ${x - 34} ${s.y} C ${x - 34} ${s.y - 40}, ${x + 26} ${s.y - 22}, ${x} ${s.y + 14}` };
  }
  const off = hasReverse ? 7 : 0;
  const dx = t.x - s.x;
  const dy = t.y - s.y;
  const horizontalGap = Math.abs(dx) - NODE_W;
  const verticalGap = Math.abs(dy) - NODE_H;
  if (verticalGap > 0 && verticalGap >= horizontalGap) {
    // top/bottom anchors with vertical bezier handles (top -> bottom layered view)
    const upward = dy < 0;
    const sy = upward ? s.y : s.y + NODE_H;
    const ty = upward ? t.y + NODE_H : t.y;
    const side = upward ? -off : off; // mutual imports (A->B, B->A) sit on opposite sides instead of overlapping
    const sx = s.x + NODE_W / 2 + side;
    const tx = t.x + NODE_W / 2 + side;
    const h = Math.max(30, Math.abs(ty - sy) / 2) * (upward ? -1 : 1);
    return { d: `M ${sx} ${sy} C ${sx} ${sy + h}, ${tx} ${ty - h}, ${tx} ${ty}` };
  }
  if (horizontalGap > 0) {
    // side anchors with horizontal bezier handles (layered view)
    const leftward = dx < 0;
    const sx = leftward ? s.x : s.x + NODE_W;
    const tx = leftward ? t.x + NODE_W : t.x;
    const side = leftward ? -off : off; // mutual imports sit on opposite sides instead of overlapping
    const sy = s.y + NODE_H / 2 + side;
    const ty = t.y + NODE_H / 2 + side;
    const h = Math.max(40, Math.abs(tx - sx) / 2) * (leftward ? -1 : 1);
    return { d: `M ${sx} ${sy} C ${sx + h} ${sy}, ${tx - h} ${ty}, ${tx} ${ty}` };
  }
  const a = boundaryPoint(s, t);
  const b = boundaryPoint(t, s);
  const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
  const nx = (-(b.y - a.y) / len) * off;
  const ny = ((b.x - a.x) / len) * off;
  return { d: `M ${a.x + nx} ${a.y + ny} L ${b.x + nx} ${b.y + ny}` };
}

interface Props {
  graph: GraphPayload;
  impact: ImpactReport | null;
  selectedId: string | null;
  loadingId: string | null;
  mode: LayoutMode;
  filters: GraphFilters;
  onModeChange: (mode: LayoutMode) => void;
  onFiltersChange: (filters: GraphFilters) => void;
  onSelect: (id: string) => void;
  onOpenFinder: () => void;
  /** Emphasize only these files (e.g. a cycle) and fit the view to them. */
  focusIds: string[] | null;
  onClearFocus: () => void;
  /** Trace-bar status while the authoritative engine result is pending, e.g. "Syncing engine…". */
  syncLabel: string | null;
  /** Highest-reach file of the loaded graph (computed from parsed edges), or null when nothing depends on anything. */
  hotspot: Hotspot | null;
  /** Heuristic architecture health of the loaded graph, or null for an empty graph. */
  health: ArchitectureHealth | null;
}

const pct = (x: number) => `${Math.round(x * 100)}%`;

function HealthBadge({ health }: { health: ArchitectureHealth }) {
  const tone =
    health.score >= 75
      ? "border-emerald-200 bg-emerald-50 text-emerald-800"
      : health.score >= 50
        ? "border-amber-200 bg-amber-50 text-amber-800"
        : "border-rose-200 bg-rose-50 text-rose-800";
  const breakdown = [
    `Architecture health ${health.score}/100 (HEURISTIC, computed from the parsed graph; not a measured quality metric)`,
    `100`,
    `− ${(HEALTH_WEIGHTS.cycles * health.cycleRatio).toFixed(1)}  cycles: ${health.cycleFiles} of ${health.files} files in a loop (${pct(health.cycleRatio)}) × ${HEALTH_WEIGHTS.cycles}`,
    `− ${(HEALTH_WEIGHTS.blast * health.avgBlastRatio).toFixed(1)}  blast radius: a change reaches ${pct(health.avgBlastRatio)} of other files on average × ${HEALTH_WEIGHTS.blast}`,
    `− ${(HEALTH_WEIGHTS.bridges * health.bridgeRatio).toFixed(1)}  bridges: ${health.bridges} of ${health.edges} edges are cross-language HTTP calls (${pct(health.bridgeRatio)}) × ${HEALTH_WEIGHTS.bridges}`,
  ].join("\n");
  return (
    <span
      tabIndex={0}
      title={breakdown}
      aria-label={breakdown.replace(/\n/g, ". ")}
      data-health={health.score}
      className={`flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-none ${tone}`}
    >
      Health <b className="tabular-nums">{health.score}</b>
      <span className="rounded bg-white/70 px-1 py-px text-[9px] font-semibold tracking-wide opacity-80">HEURISTIC</span>
    </span>
  );
}

function HotspotChip({ hotspot, selected, onSelect }: { hotspot: Hotspot; selected: boolean; onSelect: (id: string) => void }) {
  const reach = hotspot.direct + hotspot.transitive;
  const name = hotspot.id.split("/").pop() ?? hotspot.id;
  return (
    <button
      type="button"
      onClick={() => onSelect(hotspot.id)}
      aria-pressed={selected}
      title={`${hotspot.id}: changing it reaches ${reach} file${reach === 1 ? "" : "s"} (${hotspot.direct} direct, ${hotspot.transitive} transitive). Click to trace it.`}
      className={`flex min-w-0 shrink items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-none ${
        selected ? "border-orange-400 bg-orange-100 text-orange-800" : "border-orange-200 bg-orange-50 text-orange-700 hover:bg-orange-100"
      }`}
    >
      <IconFlame size={11} className="shrink-0" />
      <span className="shrink-0">Top hotspot:</span>
      <span className="min-w-0 truncate font-mono">{name}</span>
      <span className="hidden shrink-0 text-orange-500 2xl:inline">· {reach} dependents</span>
    </button>
  );
}

export default function GraphCanvas({
  graph,
  impact,
  selectedId,
  loadingId,
  mode,
  filters,
  onModeChange,
  onFiltersChange,
  onSelect,
  onOpenFinder,
  focusIds,
  onClearFocus,
  syncLabel,
  hotspot,
  health,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 800, h: 600 });
  // False until the container is measured. Before that (the prerendered HTML and the first client
  // render) the SVG gets a viewBox, so the 800x600 fit scales to any screen width without JavaScript.
  const [measured, setMeasured] = useState(false);
  const [manual, setManual] = useState<{ key: string; view: View } | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const drag = useRef<{ x: number; y: number; origin: View; moved: boolean; pointerId: number } | null>(null);
  const suppressClick = useRef(false);

  // Only use the impact report if it belongs to the current selection.
  const activeImpact = impact && impact.target_id === selectedId ? impact : null;

  const dagLayouts = useMemo(
    () => ({
      lr: layoutDag(graph.nodes, graph.edges, graph.cycles, "lr"),
      tb: layoutDag(graph.nodes, graph.edges, graph.cycles, "tb"),
    }),
    [graph],
  );
  const orientation = bestOrientation(dagLayouts.lr, dagLayouts.tb, size);
  const radialLayout = useMemo(
    () => (mode === "radial" ? layoutRadial(graph.nodes, graph.edges, activeImpact) : null),
    [graph, mode, activeImpact],
  );
  const layout = radialLayout ?? dagLayouts[orientation];
  const focusKey = focusIds?.join("\u0000") ?? "";
  const layoutKey = `${graph.repo_name}|${graph.nodes.length}|${graph.edges.length}|${mode}|${
    mode === "radial" ? (activeImpact?.target_id ?? "") : orientation
  }|${focusKey}`;
  const focusSet = useMemo(() => (focusKey ? new Set(focusKey.split("\u0000")) : null), [focusKey]);
  const fitted = useMemo(() => {
    if (!focusSet) return fitView(layout.bounds, size);
    const points = [...layout.positions].filter(([id]) => focusSet.has(id)).map(([, p]) => p);
    if (!points.length) return fitView(layout.bounds, size);
    return fitView(
      {
        minX: Math.min(...points.map((p) => p.x)),
        minY: Math.min(...points.map((p) => p.y)),
        maxX: Math.max(...points.map((p) => p.x)) + NODE_W,
        maxY: Math.max(...points.map((p) => p.y)) + NODE_H,
      },
      size,
    );
  }, [layout, size, focusSet]);
  const view = manual && manual.key === layoutKey ? manual.view : fitted;

  const bridges = useMemo(() => bridgeEdges(graph), [graph]);
  const bridgeKeys = useMemo(() => new Set(bridges.map((e) => `${e.source}\u0000${e.target}`)), [bridges]);
  const bridgeEnds = useMemo(() => new Set(bridges.flatMap((e) => [e.source, e.target])), [bridges]);
  const showBridges = filters.highlightBridges && bridges.length > 0;

  // Latest values for the native (non-passive) wheel listener.
  const latest = useRef({ view, layoutKey });
  useEffect(() => {
    latest.current = { view, layoutKey };
  });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) {
        setSize({ w: width, h: height });
        setMeasured(true);
      }
    });
    observer.observe(el);
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;
      const { view: v, layoutKey: key } = latest.current;
      const k = clampK(v.k * Math.exp(-e.deltaY * 0.0015));
      const ratio = k / v.k;
      setManual({ key, view: { k, x: px - (px - v.x) * ratio, y: py - (py - v.y) * ratio } });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      observer.disconnect();
      el.removeEventListener("wheel", onWheel);
    };
  }, []);

  const zoomBy = (factor: number) => {
    const k = clampK(view.k * factor);
    const ratio = k / view.k;
    const cx = size.w / 2;
    const cy = size.h / 2;
    setManual({ key: layoutKey, view: { k, x: cx - (cx - view.x) * ratio, y: cy - (cy - view.y) * ratio } });
  };

  const onPointerDown = (e: PointerEvent<SVGSVGElement>) => {
    suppressClick.current = false; // a pan ending on empty canvas must not swallow the next real click
    if (e.button !== 0) return;
    drag.current = { x: e.clientX, y: e.clientY, origin: view, moved: false, pointerId: e.pointerId };
  };
  const onPointerMove = (e: PointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 4) return;
    if (!d.moved) {
      d.moved = true;
      e.currentTarget.setPointerCapture(d.pointerId); // capture only once dragging, so plain clicks reach nodes
      setEdgeCard(null); // the card is anchored to screen coordinates; panning would detach it
    }
    setManual({ key: layoutKey, view: { ...d.origin, x: d.origin.x + dx, y: d.origin.y + dy } });
  };
  const endDrag = (e: PointerEvent<SVGSVGElement>) => {
    const moved = Boolean(drag.current?.moved);
    suppressClick.current = moved;
    if (!moved && e.target === e.currentTarget) setEdgeCard(null); // plain click on empty canvas unpins
    drag.current = null;
  };

  // ---- edge relationship card: hover previews, click pins ----
  const [edgeCard, setEdgeCard] = useState<{ key: string; x: number; y: number; pinned: boolean } | null>(null);
  const pointAt = (e: { clientX: number; clientY: number }) => {
    const rect = containerRef.current?.getBoundingClientRect();
    return { x: e.clientX - (rect?.left ?? 0), y: e.clientY - (rect?.top ?? 0) };
  };
  const onEdgeEnter = (key: string, e: PointerEvent<SVGPathElement>) => {
    if (drag.current?.moved) return;
    setEdgeCard((c) => (c?.pinned ? c : { key, ...pointAt(e), pinned: false }));
  };
  const onEdgeLeave = () => setEdgeCard((c) => (c?.pinned ? c : null));
  const cardPinned = Boolean(edgeCard?.pinned);
  useEffect(() => {
    if (!cardPinned) return;
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && setEdgeCard(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cardPinned]);
  const onEdgeClick = (key: string, e: MouseEvent<SVGPathElement>) => {
    if (suppressClick.current) {
      suppressClick.current = false;
      return;
    }
    setEdgeCard({ key, ...pointAt(e), pinned: true });
  };
  const edgeKey = (source: string, target: string) => `${source}\u0000${target}`;
  const nodeById = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph.nodes]);

  const roles = useMemo(() => impactRoles(activeImpact), [activeImpact]);
  const groups = useMemo(() => cycleGroups(graph.cycles), [graph.cycles]);
  const query = filters.query.trim().toLowerCase();

  const roleOf = (id: string): ImpactRole => {
    if (id === selectedId) return "seed";
    const r = roles.get(id);
    if (r === "direct" && filters.showDirect) return "direct";
    if (r === "transitive" && filters.showTransitive) return "transitive";
    return "none";
  };
  const hasSelection = Boolean(selectedId);
  const nodeOpacity = (node: CodeNode, role: ImpactRole) => {
    if (focusSet) return focusSet.has(node.id) ? 1 : 0.15;
    if (query && !node.id.toLowerCase().includes(query)) return 0.25;
    if (showBridges) return bridgeEnds.has(node.id) || role === "seed" ? 1 : 0.3;
    if (hasSelection && activeImpact && filters.dimUnaffected && role === "none") return 0.35;
    return 1;
  };

  const edgeSet = useMemo(() => new Set(graph.edges.map((e) => `${e.source}\u0000${e.target}`)), [graph.edges]);

  const activate = (id: string) => {
    if (suppressClick.current) {
      suppressClick.current = false;
      return;
    }
    onSelect(id);
  };
  const onNodeKey = (e: KeyboardEvent<SVGGElement>, id: string) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onSelect(id);
    }
  };

  const toggle = (key: keyof Omit<GraphFilters, "query">) => onFiltersChange({ ...filters, [key]: !filters[key] });

  return (
    <div className="relative flex h-full min-h-0 flex-col bg-slate-50">
      {/* toolbar */}
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-slate-200 bg-white px-3 whitespace-nowrap">
        <div className="relative">
          <button
            type="button"
            onClick={() => setFiltersOpen((o) => !o)}
            className={`flex h-7 items-center gap-1.5 rounded-md border px-2 text-xs font-medium ${
              filtersOpen ? "border-sky-300 bg-sky-50 text-sky-700" : "border-slate-200 text-slate-600 hover:bg-slate-50"
            }`}
            aria-expanded={filtersOpen}
            title="Graph filters"
          >
            <IconFilter size={14} />
            <span className="hidden 2xl:inline">Filters</span>
          </button>
          {filtersOpen && (
            <>
              <button
                type="button"
                aria-label="Close filters"
                className="fixed inset-0 z-20 cursor-default"
                onClick={() => setFiltersOpen(false)}
              />
              <div className="absolute left-0 top-full z-30 mt-1 w-64 rounded-lg border border-slate-200 bg-white p-3 shadow-lg">
                <input
                  value={filters.query}
                  onChange={(e) => onFiltersChange({ ...filters, query: e.target.value })}
                  placeholder="Filter files by path…"
                  aria-label="Filter files by path"
                  className="mb-2 h-8 w-full rounded-md border border-slate-200 px-2 text-xs outline-none focus:border-sky-400"
                />
                <FilterChecks filters={filters} onToggle={toggle} />
              </div>
            </>
          )}
        </div>

        <div className="flex h-7 items-center rounded-md bg-slate-100 p-0.5 text-xs font-medium">
          {(
            [
              ["dag", "Hierarchical", "DAG"],
              ["radial", "Radial", "Blast"],
            ] as const
          ).map(([m, first, second]) => (
            <button
              key={m}
              type="button"
              onClick={() => onModeChange(m)}
              className={`h-6 rounded px-2.5 ${mode === m ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-800"}`}
              aria-pressed={mode === m}
              aria-label={`${first} ${second}`}
            >
              {m === "dag" ? <span className="hidden 2xl:inline">{first} </span> : `${first} `}
              {m === "dag" ? second : <span className="hidden 2xl:inline">{second}</span>}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={onOpenFinder}
          title="Find a file or symbol (/ or Ctrl+K)"
          aria-label="Find file or symbol"
          className="flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-slate-200 px-2 text-xs text-slate-500 hover:bg-slate-50 hover:text-slate-800"
        >
          <IconSearch size={13} />
          <span className="hidden 2xl:inline">Find</span>
          <kbd className="hidden rounded border border-slate-200 px-1 font-mono text-[10px] leading-4 text-slate-400 xl:inline">/</kbd>
        </button>

        {graph.cycles.length > 0 && (
          <span
            className="flex shrink-0 items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-xs font-medium text-rose-700"
            title={graph.cycles.map((c) => c.description).join("\n")}
          >
            <IconCycle size={12} />
            {graph.cycles.length} {graph.cycles.length === 1 ? "cycle" : "cycles"}
          </span>
        )}

        {bridges.length > 0 && (
          <button
            type="button"
            onClick={() => onFiltersChange({ ...filters, highlightBridges: !filters.highlightBridges })}
            aria-pressed={filters.highlightBridges}
            title={`${bridges.length} cross-language bridge${bridges.length === 1 ? "" : "s"}: TS/JS fetch calls matched to Python routes. Click to ${
              filters.highlightBridges ? "stop highlighting" : "highlight them"
            }.`}
            className={`flex h-6 shrink-0 items-center gap-1 rounded-full border px-2 text-xs font-medium leading-none ${
              filters.highlightBridges ? "border-violet-400 bg-violet-100 text-violet-800" : "border-violet-200 bg-violet-50 text-violet-700 hover:bg-violet-100"
            }`}
          >
            <IconBridge size={12} />
            {bridges.length} {bridges.length === 1 ? "bridge" : "bridges"}
          </button>
        )}

        {focusSet && (
          <button
            type="button"
            onClick={onClearFocus}
            title="Show the whole graph again"
            className="flex h-6 shrink-0 items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2 text-xs font-medium leading-none text-rose-700 hover:bg-rose-100"
          >
            Focused: {focusSet.size} files <IconX size={11} />
          </button>
        )}

        <div className="ml-auto flex items-center gap-1">
          <span className="mr-1 hidden w-10 text-right text-[11px] tabular-nums text-slate-400 2xl:inline">
            {Math.round(view.k * 100)}%
          </span>
          <ToolButton label="Zoom out" onClick={() => zoomBy(1 / 1.25)}>
            <IconMinus size={14} />
          </ToolButton>
          <ToolButton label="Zoom in" onClick={() => zoomBy(1.25)}>
            <IconPlus size={14} />
          </ToolButton>
          <ToolButton label="Reset view (fit to screen)" onClick={() => setManual(null)}>
            <IconFit size={14} />
          </ToolButton>
        </div>
      </div>

      {/* trace bar */}
      <div className="flex h-9 shrink-0 items-center gap-2 border-b border-slate-200 bg-white/70 px-3 text-xs whitespace-nowrap">
        {selectedId ? (
          <>
            <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: ROLE_COLORS.seed }} />
            {/* Phones: the label and the sync text give way so the health badge and hotspot chip stay on screen. */}
            <span className="hidden shrink-0 font-medium text-slate-600 sm:inline">Blast trace:</span>
            <code className="min-w-0 truncate rounded bg-sky-50 px-1.5 py-0.5 font-mono text-sky-700" title={selectedId}>
              {selectedId}
            </code>
            {syncLabel && (
              <span
                className="flex shrink-0 items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600"
                role="status"
                title="Blast radius shown from the in-browser analysis; confirming with the backend engine"
              >
                <IconSpinner size={11} /> <span className="sr-only sm:not-sr-only">{syncLabel}</span>
              </span>
            )}
            <span className="ml-auto flex min-w-0 items-center gap-2">
              {health && <HealthBadge health={health} />}
              {hotspot && <HotspotChip hotspot={hotspot} selected={hotspot.id === selectedId} onSelect={onSelect} />}
              {activeImpact && (
                <span className="hidden shrink-0 text-slate-500 min-[1200px]:inline">
                  <b className="text-orange-700">{activeImpact.direct_impacts.length}</b> direct ·{" "}
                  <b className="text-yellow-700">{activeImpact.transitive_impacts.length}</b> transitive
                </span>
              )}
            </span>
          </>
        ) : (
          <>
            <span className="hidden min-w-0 truncate text-slate-500 sm:inline">Click any file to trace its blast radius. Drag to pan, scroll to zoom.</span>
            <span className="ml-auto flex min-w-0 items-center gap-2">
              {syncLabel && (
                <span className="flex shrink-0 items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600" role="status">
                  <IconSpinner size={11} /> <span className="sr-only sm:not-sr-only">{syncLabel}</span>
                </span>
              )}
              {health && <HealthBadge health={health} />}
              {hotspot && <HotspotChip hotspot={hotspot} selected={false} onSelect={onSelect} />}
            </span>
          </>
        )}
      </div>

      {/* canvas */}
      <div
        ref={containerRef}
        className="relative min-h-0 flex-1 overflow-hidden"
        style={{
          backgroundColor: "var(--ll-canvas)",
          backgroundImage: "radial-gradient(circle, var(--ll-dot) 1px, transparent 1px)",
          backgroundSize: "20px 20px",
        }}
      >
        <svg
          className="h-full w-full touch-none select-none"
          viewBox={measured ? undefined : `0 0 ${size.w} ${size.h}`}
          preserveAspectRatio="xMidYMid meet"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          role="group"
          aria-label={`Dependency graph of ${graph.repo_name}: ${graph.nodes.length} files. Each file is a button that traces its blast radius.`}
        >
          <defs>
            {(["none", "direct", "transitive", "cycle", "bridge"] as const).map((k) => (
              <marker
                key={k}
                id={`ll-arrow-${k}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M 0 0 L 10 5 L 0 10 z" style={{ fill: k === "none" ? "var(--ll-edge)" : ROLE_COLORS[k] }} />
              </marker>
            ))}
          </defs>
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {graph.edges.map((edge) => {
              const s = layout.positions.get(edge.source);
              const t = layout.positions.get(edge.target);
              if (!s || !t) return null;
              const self = edge.source === edge.target;
              const reverse = edgeSet.has(`${edge.target}\u0000${edge.source}`);
              const { d } = edgeGeometry(s, t, reverse && !self, self);
              const rs = roleOf(edge.source);
              const rt = roleOf(edge.target);
              const onPath = (rs === "direct" || rs === "transitive") && rt !== "none";
              const inCycle =
                filters.highlightCycles &&
                groups.has(edge.source) &&
                groups.get(edge.source) === groups.get(edge.target);
              const key = edgeKey(edge.source, edge.target);
              const isBridge = showBridges && bridgeKeys.has(key);
              const kind: "none" | "direct" | "transitive" | "cycle" | "bridge" = isBridge
                ? "bridge"
                : onPath
                  ? (rs as "direct" | "transitive")
                  : inCycle
                    ? "cycle"
                    : "none";
              const inFocus = focusSet ? focusSet.has(edge.source) && focusSet.has(edge.target) : true;
              const dim =
                !inFocus ||
                (showBridges && !isBridge) ||
                (!showBridges && hasSelection && activeImpact !== null && filters.dimUnaffected && !onPath && !inCycle) ||
                (query !== "" && !edge.source.toLowerCase().includes(query) && !edge.target.toLowerCase().includes(query));
              const focused = edgeCard?.key === key;
              return (
                <g key={`${edge.source}->${edge.target}`}>
                  <path
                    data-edge={`${edge.source}->${edge.target}`}
                    data-bridge={isBridge ? "true" : undefined}
                    d={d}
                    fill="none"
                    style={{ stroke: kind === "none" ? (focused ? "var(--ll-edge-focus)" : "var(--ll-edge)") : ROLE_COLORS[kind] }}
                    strokeWidth={(isBridge ? 2.8 : onPath ? 2.2 : 1.4) + (focused ? 1.4 : 0)}
                    strokeDasharray={kind === "cycle" ? "6 4" : edge.relation === "calls" && !isBridge ? "2 3" : undefined}
                    markerEnd={`url(#ll-arrow-${kind})`}
                    opacity={focused ? 1 : dim ? (focusSet ? 0.08 : 0.2) : 0.9}
                    pointerEvents="none"
                  />
                  {/* wide invisible hit area: the drawn line is too thin to hover */}
                  <path
                    data-edge-hit={`${edge.source}->${edge.target}`}
                    d={d}
                    fill="none"
                    stroke="transparent"
                    strokeWidth={12 / Math.max(view.k, 0.5)}
                    pointerEvents="stroke"
                    className="cursor-pointer"
                    onPointerEnter={(e) => onEdgeEnter(key, e)}
                    onPointerLeave={onEdgeLeave}
                    onClick={(e) => onEdgeClick(key, e)}
                  />
                </g>
              );
            })}

            {graph.nodes.map((node) => {
              const p = layout.positions.get(node.id);
              if (!p) return null;
              const role = roleOf(node.id);
              const inCycle = filters.highlightCycles && groups.has(node.id);
              const bridgeEnd = showBridges && bridgeEnds.has(node.id) && role === "none";
              const stroke =
                role === "none"
                  ? bridgeEnd
                    ? ROLE_COLORS.bridge
                    : inCycle
                      ? ROLE_COLORS.cycle
                      : "var(--ll-node-border)"
                  : ROLE_COLORS[role];
              const badge = role === "seed" ? "SEED" : role === "direct" ? "L1" : role === "transitive" ? "L2+" : null;
              return (
                <g
                  key={node.id}
                  transform={`translate(${p.x} ${p.y})`}
                  opacity={nodeOpacity(node, role)}
                  className="cursor-pointer outline-none [&:focus-visible>rect.ll-body]:stroke-sky-500"
                  role="button"
                  tabIndex={0}
                  aria-label={`${node.path}, ${node.risk_level} risk${badge ? `, ${badge}` : ""}`}
                  onClick={() => activate(node.id)}
                  onKeyDown={(e) => onNodeKey(e, node.id)}
                >
                  <title>{`${node.path}${node.summary ? `\n${node.summary}` : ""}${
                    node.symbols?.length ? `\nDefines: ${node.symbols.slice(0, 8).map((s) => s.name).join(", ")}${node.symbols.length > 8 ? ", …" : ""}` : ""
                  }`}</title>
                  {inCycle && (
                    <rect
                      x={-5}
                      y={-5}
                      width={NODE_W + 10}
                      height={NODE_H + 10}
                      rx={11}
                      fill="none"
                      stroke={ROLE_COLORS.cycle}
                      strokeWidth={1.5}
                      strokeDasharray="5 4"
                    />
                  )}
                  {loadingId === node.id && (
                    <rect
                      x={-4}
                      y={-4}
                      width={NODE_W + 8}
                      height={NODE_H + 8}
                      rx={10}
                      fill="none"
                      stroke={ROLE_COLORS.seed}
                      strokeWidth={2}
                      className="animate-pulse"
                    />
                  )}
                  <rect
                    className="ll-body"
                    width={NODE_W}
                    height={NODE_H}
                    rx={8}
                    style={{
                      fill:
                        role === "seed"
                          ? "var(--ll-seed-fill)"
                          : role === "direct"
                            ? "var(--ll-direct-fill)"
                            : role === "transitive"
                              ? "var(--ll-transitive-fill)"
                              : bridgeEnd
                                ? "var(--ll-bridge-fill)"
                                : "var(--ll-node)",
                      stroke,
                    }}
                    strokeWidth={role === "none" && !bridgeEnd ? 1 : 2}
                  />
                  <rect x={0} y={10} width={3} height={NODE_H - 20} rx={1.5} fill={RISK_COLORS[node.risk_level]} />
                  <text x={12} y={21} className="fill-slate-900 font-mono text-[12px] font-semibold">
                    {truncate(node.label, badge ? 17 : 22)}
                  </text>
                  <text x={12} y={38} className="fill-slate-500 font-mono text-[10px]">
                    {(node.symbols?.length ?? 0) > 0
                      ? `${truncateStart(dirOf(node.path), 15)} · ${node.symbols!.length} sym`
                      : truncateStart(dirOf(node.path), 26)}
                  </text>
                  {badge && (
                    <g transform={`translate(${NODE_W - (badge.length * 6 + 14)} 8)`}>
                      <rect width={badge.length * 6 + 8} height={15} rx={4} style={{ fill: stroke }} />
                      <text x={4} y={11} className="fill-white font-mono text-[9px] font-bold">
                        {badge}
                      </text>
                    </g>
                  )}
                  {inCycle && (
                    <g transform={`translate(${NODE_W - 9} ${NODE_H - 9})`}>
                      <circle r={8} fill={ROLE_COLORS.cycle} />
                      <text x={0} y={3.5} textAnchor="middle" className="fill-white text-[10px] font-bold">
                        ↻
                      </text>
                    </g>
                  )}
                </g>
              );
            })}
          </g>
        </svg>
        {edgeCard && (
          <EdgeCard
            card={edgeCard}
            graph={graph}
            nodeById={nodeById}
            inCycle={(a, b) => groups.has(a) && groups.get(a) === groups.get(b)}
            size={size}
            onClose={() => setEdgeCard(null)}
            onSelect={(id) => {
              setEdgeCard(null);
              onSelect(id);
            }}
          />
        )}
      </div>

      {/* legend (phones: bottom padding keeps the floating "Inspector & AI" button off the last row) */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-t border-slate-200 bg-white px-3 pt-2 pb-16 text-[11px] text-slate-600 md:pb-2">
        <Legend color={ROLE_COLORS.seed} label="Seed (changed file)" />
        <Legend color={ROLE_COLORS.direct} label="Direct impact (L1)" />
        <Legend color={ROLE_COLORS.transitive} label="Transitive impact (L2+)" />
        {graph.cycles.length > 0 && <Legend color={ROLE_COLORS.cycle} label="Circular dependency" dashed />}
        {bridges.length > 0 && <Legend color={ROLE_COLORS.bridge} label="Cross-language bridge (HTTP)" />}
        <span className="flex items-center gap-1 whitespace-nowrap">
          <span className="font-mono text-slate-400">A → B</span> A depends on B (import or HTTP call)
        </span>
        <span className="flex items-center gap-1.5 whitespace-nowrap">
          Risk:
          {(["high", "medium", "low"] as const).map((r) => (
            <span key={r} className="flex items-center gap-0.5">
              <span className="h-2.5 w-1 rounded-sm" style={{ background: RISK_COLORS[r] }} />
              {r}
            </span>
          ))}
        </span>
      </div>
    </div>
  );
}

const LANG_SHORT = { python: "Python", typescript: "TS", javascript: "JS", go: "Go", java: "Java", csharp: "C#", php: "PHP" } as const;
const CARD_W = 288;

function EdgeCard({
  card,
  graph,
  nodeById,
  inCycle,
  size,
  onClose,
  onSelect,
}: {
  card: { key: string; x: number; y: number; pinned: boolean };
  graph: GraphPayload;
  nodeById: Map<string, CodeNode>;
  inCycle: (a: string, b: string) => boolean;
  size: { w: number; h: number };
  onClose: () => void;
  onSelect: (id: string) => void;
}) {
  const [source, target] = card.key.split("\u0000");
  const cardRef = useRef<HTMLDivElement>(null);

  // After layout, move the card off the two files it describes: try right, left, below, then above
  // the pointer and keep the first spot that fits the canvas without covering either node.
  useLayoutEffect(() => {
    const el = cardRef.current;
    const host = el?.offsetParent as HTMLElement | null;
    if (!el || !host) return;
    const origin = host.getBoundingClientRect();
    const boxes = [source, target]
      .map((id) => host.querySelector(`svg g[role="button"][aria-label^="${CSS.escape(id)},"]`)?.getBoundingClientRect())
      .filter((r): r is DOMRect => Boolean(r))
      .map((r) => ({ l: r.left - origin.left, t: r.top - origin.top, r: r.right - origin.left, b: r.bottom - origin.top }));
    const w = el.offsetWidth;
    const h = el.offsetHeight;
    const gap = 14;
    const clampX = (x: number) => Math.max(8, Math.min(x, size.w - w - 8));
    const clampY = (y: number) => Math.max(8, Math.min(y, size.h - h - 8));
    const right = Math.max(card.x, ...boxes.map((b) => b.r));
    const left = Math.min(card.x, ...boxes.map((b) => b.l));
    const below = Math.max(card.y, ...boxes.map((b) => b.b));
    const above = Math.min(card.y, ...boxes.map((b) => b.t));
    const candidates = [
      { x: clampX(card.x + gap), y: clampY(card.y - h / 2) },
      { x: clampX(card.x - gap - w), y: clampY(card.y - h / 2) },
      { x: clampX(card.x - w / 2), y: clampY(card.y + gap) },
      { x: clampX(card.x - w / 2), y: clampY(card.y - gap - h) },
      // short edges: step clear of both endpoint boxes
      { x: clampX(right + gap), y: clampY(card.y - h / 2) },
      { x: clampX(left - gap - w), y: clampY(card.y - h / 2) },
      { x: clampX(card.x - w / 2), y: clampY(below + gap) },
      { x: clampX(card.x - w / 2), y: clampY(above - gap - h) },
    ];
    const free = (c: { x: number; y: number }) =>
      boxes.every((b) => c.x + w <= b.l || c.x >= b.r || c.y + h <= b.t || c.y >= b.b);
    const pick = candidates.find(free);
    if (pick) {
      el.style.left = `${pick.x}px`;
      el.style.top = `${pick.y}px`;
    }
  }, [card.x, card.y, card.key, source, target, size.w, size.h]);

  const edge = graph.edges.find((e) => e.source === source && e.target === target);
  if (!edge) return null;
  const s = nodeById.get(source);
  const t = nodeById.get(target);
  const crossLanguage = Boolean(s?.language && t?.language && (s.language === "python") !== (t.language === "python"));
  const cyclic = inCycle(source, target);
  const symbols = edge.symbols ?? [];
  const isCall = edge.relation === "calls";
  const left = Math.max(8, Math.min(card.x + 14, size.w - CARD_W - 8));
  const top = Math.max(8, Math.min(card.y + 14, size.h - 190));

  return (
    <div
      ref={cardRef}
      role={card.pinned ? "dialog" : "tooltip"}
      aria-label={`Dependency ${source} to ${target}`}
      data-edge-card={`${source}->${target}`}
      className={`absolute z-20 rounded-lg border border-slate-200 bg-white p-3 text-xs shadow-xl ${card.pinned ? "" : "pointer-events-none"}`}
      style={{ left, top, width: CARD_W }}
      onPointerDown={(e) => e.stopPropagation()}
    >
      <div className="mb-2 flex flex-wrap items-center gap-1">
        <span
          className={`whitespace-nowrap rounded px-1.5 py-px text-[10px] font-semibold uppercase ${
            isCall ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-700"
          }`}
        >
          {isCall ? (crossLanguage ? "HTTP call · cross-language" : "HTTP call") : edge.relation}
        </span>
        {cyclic && (
          <span className="flex items-center gap-1 whitespace-nowrap rounded bg-rose-50 px-1.5 py-px text-[10px] font-semibold uppercase text-rose-700">
            <IconCycle size={10} /> circular dependency
          </span>
        )}

        {card.pinned && (
          <button type="button" onClick={onClose} aria-label="Close" className="ml-auto rounded px-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
            ×
          </button>
        )}
      </div>
      <div className="space-y-0.5 font-mono">
        {[source, target].map((id, i) => (
          <div key={id} className="flex items-center gap-1.5">
            <span className="w-3 shrink-0 text-slate-400">{i === 0 ? "" : "→"}</span>
            {card.pinned ? (
              <button type="button" onClick={() => onSelect(id)} className="min-w-0 truncate text-left text-slate-900 hover:text-sky-700 hover:underline" title={`Trace ${id}`}>
                {id}
              </button>
            ) : (
              <span className="min-w-0 truncate text-slate-900">{id}</span>
            )}
            {nodeById.get(id)?.language && (
              <span className="ml-auto shrink-0 font-sans text-[10px] text-slate-400">{LANG_SHORT[nodeById.get(id)!.language!]}</span>
            )}
          </div>
        ))}
      </div>
      <div className="mt-2 border-t border-slate-100 pt-2">
        <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          {isCall ? "Matched routes" : symbols.length ? `References ${symbols.length} symbol${symbols.length === 1 ? "" : "s"}` : "References"}
        </p>
        {symbols.length ? (
          <div className="flex flex-wrap gap-1">
            {symbols.map((name) => (
              <span
                key={name}
                className={`max-w-full truncate rounded px-1.5 py-px font-mono text-[10px] ring-1 ${
                  isCall ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-slate-50 text-slate-700 ring-slate-200"
                }`}
              >
                {name}
              </span>
            ))}
          </div>
        ) : (
          <p className="text-[11px] text-slate-500">Whole-module import: no specific names matched in the target.</p>
        )}
      </div>
      {!card.pinned && <p className="mt-2 text-[10px] text-slate-400">Click the edge to pin this card.</p>}
    </div>
  );
}

export function FilterChecks({
  filters,
  onToggle,
}: {
  filters: GraphFilters;
  onToggle: (key: keyof Omit<GraphFilters, "query">) => void;
}) {
  const items: [keyof Omit<GraphFilters, "query">, string, string][] = [
    ["showDirect", "Direct dependents (L1)", "accent-orange-500"],
    ["showTransitive", "Transitive (L2+)", "accent-yellow-500"],
    ["highlightCycles", "Highlight cycles", "accent-rose-600"],
    ["dimUnaffected", "Dim unaffected files", "accent-sky-600"],
    ["highlightBridges", "Cross-language bridges", "accent-violet-600"],
  ];
  return (
    <div className="space-y-1.5">
      {items.map(([key, label, accent]) => (
        <label key={key} className="flex cursor-pointer items-center gap-2 text-xs text-slate-700 whitespace-nowrap">
          <input type="checkbox" checked={filters[key]} onChange={() => onToggle(key)} className={`h-3.5 w-3.5 ${accent}`} />
          {label}
        </label>
      ))}
    </div>
  );
}

function ToolButton({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      className="flex h-7 w-7 items-center justify-center rounded-md border border-slate-200 text-slate-600 hover:bg-slate-50"
    >
      {children}
    </button>
  );
}

function Legend({ color, label, dashed = false }: { color: string; label: string; dashed?: boolean }) {
  return (
    <span className="flex items-center gap-1.5 whitespace-nowrap">
      <span
        className="h-2.5 w-2.5 rounded-sm"
        style={dashed ? { border: `1.5px dashed ${color}` } : { background: color }}
      />
      {label}
    </span>
  );
}
