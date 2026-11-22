import type { CodeEdge, CodeNode, CycleInfo, ImpactReport } from "./types";

export const NODE_W = 184;
export const NODE_H = 52;
const GAP_X = 96;
const GAP_Y = 28;
const GAP_TB_X = 32;
const GAP_TB_Y = 64;

export interface Point {
  x: number; // top-left
  y: number;
}

export interface Bounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface Layout {
  positions: Map<string, Point>;
  bounds: Bounds;
}

export type LayoutMode = "dag" | "radial";

/** Map every node in a cycle to a group index; others are absent. */
export function cycleGroups(cycles: CycleInfo[]): Map<string, number> {
  const groups = new Map<string, number>();
  cycles.forEach((cycle, i) => cycle.nodes.forEach((id) => groups.set(id, i)));
  return groups;
}

function boundsOf(positions: Map<string, Point>): Bounds {
  if (positions.size === 0) return { minX: 0, minY: 0, maxX: NODE_W, maxY: NODE_H };
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of positions.values()) {
    minX = Math.min(minX, p.x);
    minY = Math.min(minY, p.y);
    maxX = Math.max(maxX, p.x + NODE_W);
    maxY = Math.max(maxY, p.y + NODE_H);
  }
  return { minX, minY, maxX, maxY };
}

/**
 * Layered layout: files with no dependencies sit in column 0, and each dependent sits one column
 * right of its deepest dependency, so blast radius flows left -> right. Cycle members are collapsed
 * into one component first, which keeps layering finite on circular imports.
 */
export type Orientation = "lr" | "tb";

/** Pick the orientation whose fitted scale is larger, so long chains don't shrink to unreadable text. */
export function bestOrientation(lr: Layout, tb: Layout, size: { w: number; h: number }): Orientation {
  const scale = (b: Bounds) => Math.min(size.w / Math.max(b.maxX - b.minX, 1), size.h / Math.max(b.maxY - b.minY, 1));
  return scale(tb.bounds) > scale(lr.bounds) * 1.05 ? "tb" : "lr";
}

export function layoutDag(nodes: CodeNode[], edges: CodeEdge[], cycles: CycleInfo[], orientation: Orientation = "lr"): Layout {
  const known = new Set(nodes.map((n) => n.id));
  const groups = cycleGroups(cycles);
  const comp = (id: string) => (groups.has(id) ? `cycle:${groups.get(id)}` : id);

  const deps = new Map<string, Set<string>>(); // component -> components it depends on
  for (const n of nodes) deps.set(comp(n.id), deps.get(comp(n.id)) ?? new Set());
  for (const e of edges) {
    if (!known.has(e.source) || !known.has(e.target)) continue;
    const a = comp(e.source);
    const b = comp(e.target);
    if (a !== b) deps.get(a)!.add(b);
  }

  const level = new Map<string, number>();
  const visiting = new Set<string>();
  const levelOf = (c: string): number => {
    const cached = level.get(c);
    if (cached !== undefined) return cached;
    if (visiting.has(c)) return 0; // defensive: should not happen after condensation
    visiting.add(c);
    let lv = 0;
    for (const d of deps.get(c) ?? []) lv = Math.max(lv, levelOf(d) + 1);
    visiting.delete(c);
    level.set(c, lv);
    return lv;
  };

  const columns = new Map<number, string[]>();
  for (const n of [...nodes].sort((a, b) => a.id.localeCompare(b.id))) {
    const lv = levelOf(comp(n.id));
    columns.set(lv, [...(columns.get(lv) ?? []), n.id]);
  }

  // One barycenter pass: order each column by the mean row of its dependencies to reduce crossings.
  const row = new Map<string, number>();
  const neighbors = new Map<string, string[]>();
  for (const e of edges) {
    neighbors.set(e.source, [...(neighbors.get(e.source) ?? []), e.target]);
    neighbors.set(e.target, [...(neighbors.get(e.target) ?? []), e.source]);
  }
  const sortedLevels = [...columns.keys()].sort((a, b) => a - b);
  for (const lv of sortedLevels) {
    const ids = columns.get(lv)!;
    const score = (id: string) => {
      const placed = (neighbors.get(id) ?? []).filter((nb) => row.has(nb)).map((nb) => row.get(nb)!);
      return placed.length ? placed.reduce((s, v) => s + v, 0) / placed.length : Number.MAX_SAFE_INTEGER;
    };
    ids.sort((a, b) => score(a) - score(b) || a.localeCompare(b));
    ids.forEach((id, i) => row.set(id, i));
  }

  // A level with more files than `wrap` is split into several adjacent lanes, so flat graphs (many
  // files without in-repo dependencies) form a grid instead of one unreadably long row/column.
  const wrap = Math.max(6, Math.ceil(Math.sqrt(nodes.length) * 1.5));
  const laneWidth = Math.min(wrap, Math.max(1, ...[...columns.values()].map((c) => c.length)));
  const positions = new Map<string, Point>();
  let lane = 0;
  for (const lv of sortedLevels) {
    const ids = columns.get(lv)!;
    const lanes = Math.ceil(ids.length / wrap);
    for (let l = 0; l < lanes; l++) {
      const chunk = ids.slice(l * wrap, (l + 1) * wrap);
      if (orientation === "lr") {
        const offset = ((laneWidth - chunk.length) * (NODE_H + GAP_Y)) / 2; // center shorter columns
        chunk.forEach((id, i) => positions.set(id, { x: (lane + l) * (NODE_W + GAP_X), y: offset + i * (NODE_H + GAP_Y) }));
      } else {
        // top -> bottom: dependencies on top, dependents below (blast flows downward)
        const offset = ((laneWidth - chunk.length) * (NODE_W + GAP_TB_X)) / 2;
        chunk.forEach((id, i) => positions.set(id, { x: offset + i * (NODE_W + GAP_TB_X), y: (lane + l) * (NODE_H + GAP_TB_Y) }));
      }
    }
    lane += lanes;
  }
  return { positions, bounds: boundsOf(positions) };
}

function ring(ids: string[], radius: number, phase: number, positions: Map<string, Point>) {
  ids.forEach((id, i) => {
    const angle = phase + (2 * Math.PI * i) / ids.length;
    positions.set(id, { x: Math.cos(angle) * radius - NODE_W / 2, y: Math.sin(angle) * radius - NODE_H / 2 });
  });
}

/** Radius large enough that `count` node boxes fit around the circle without overlapping. */
function ringRadius(count: number, min: number): number {
  return Math.max(min, (count * (NODE_W * 0.72 + 24)) / (2 * Math.PI));
}

/**
 * Radial blast view: seed in the center, direct dependents on ring 1, transitive on ring 2,
 * unaffected files on the outer ring. Without a selection, the file with the most dependents is centered.
 */
export function layoutRadial(nodes: CodeNode[], edges: CodeEdge[], impact: ImpactReport | null): Layout {
  const positions = new Map<string, Point>();
  if (nodes.length === 0) return { positions, bounds: boundsOf(positions) };

  let seed = impact?.target_id;
  if (!seed || !nodes.some((n) => n.id === seed)) {
    const fanIn = new Map<string, number>();
    for (const e of edges) fanIn.set(e.target, (fanIn.get(e.target) ?? 0) + 1);
    seed = [...nodes].sort((a, b) => (fanIn.get(b.id) ?? 0) - (fanIn.get(a.id) ?? 0) || a.id.localeCompare(b.id))[0].id;
  }
  const direct = impact?.target_id === seed ? impact.direct_impacts : [];
  const transitive = impact?.target_id === seed ? impact.transitive_impacts : [];
  const used = new Set([seed, ...direct, ...transitive]);
  const rest = nodes.map((n) => n.id).filter((id) => !used.has(id)).sort();

  positions.set(seed, { x: -NODE_W / 2, y: -NODE_H / 2 });
  let r = 0;
  for (const [ids, phase] of [
    [direct, -Math.PI / 2],
    [transitive, -Math.PI / 3],
    [rest, -Math.PI / 4],
  ] as const) {
    if (ids.length === 0) continue;
    r = ringRadius(ids.length, r + NODE_W + 40);
    ring([...ids], r, phase, positions);
  }
  return { positions, bounds: boundsOf(positions) };
}

/** Role of each node relative to an impact report. */
export function impactRoles(impact: ImpactReport | null): Map<string, "seed" | "direct" | "transitive"> {
  const roles = new Map<string, "seed" | "direct" | "transitive">();
  if (!impact) return roles;
  impact.transitive_impacts.forEach((id) => roles.set(id, "transitive"));
  impact.direct_impacts.forEach((id) => roles.set(id, "direct"));
  roles.set(impact.target_id, "seed");
  return roles;
}
