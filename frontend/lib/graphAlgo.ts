/**
 * In-browser graph algorithms over the parsed GraphPayload. Pure functions, no network.
 * `localBlastRadius` mirrors backend/app/graph_engine.py `compute_blast_radius` exactly (same BFS,
 * risk formula, code-point sort order and notes text) so the optimistic preview and the
 * authoritative engine result are identical.
 */
import type { CodeEdge, CodeNode, CycleInfo, GraphPayload, ImpactReport, Language } from "./types";

/** Code-point order, identical to Python's sorted() for these strings (localeCompare is not). */
export const byCodePoint = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** V2 adds function-level nodes; every file-level view must ignore them. */
export const isFileNode = (n: CodeNode) => (n.node_type ?? "file") === "file";

/** The file-level graph: file nodes plus the edges between them (no `contains`, no functions). */
export function fileOnlyGraph(graph: GraphPayload): GraphPayload {
  const nodes = graph.nodes.filter(isFileNode);
  const ids = new Set(nodes.map((n) => n.id));
  return { ...graph, nodes, edges: graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target)) };
}

/**
 * The internal function graph of one file: its function nodes and the `calls` edges between them.
 * Only calls whose target is a function of the same file are kept, so the view never points at a
 * node it does not draw (a call into another file stays invisible here by design).
 */
export function getFunctionSubgraph(graph: GraphPayload, filePath: string): { nodes: CodeNode[]; edges: CodeEdge[] } {
  const nodes = graph.nodes
    .filter((n) => n.node_type === "function" && n.path === filePath)
    .sort((a, b) => (a.start_line ?? 0) - (b.start_line ?? 0) || byCodePoint(a.label, b.label));
  const ids = new Set(nodes.map((n) => n.id));
  const edges = graph.edges.filter((e) => e.relation === "calls" && ids.has(e.source) && ids.has(e.target));
  return { nodes, edges };
}

/** The source line a function node points at, or null when the backend sent none. */
export function functionFocusLine(node: CodeNode | undefined): number | null {
  const line = node?.start_line;
  return typeof line === "number" && Number.isInteger(line) && line >= 1 ? line : null;
}

function reverseAdjacency(edges: CodeEdge[]): Map<string, Set<string>> {
  const reverse = new Map<string, Set<string>>();
  for (const e of edges) {
    if (!reverse.has(e.target)) reverse.set(e.target, new Set());
    reverse.get(e.target)!.add(e.source);
  }
  return reverse;
}

/** BFS over "who depends on me". Returns hop distance per reached node (target = 0). */
function dependentsByDistance(targetIds: string[], edges: CodeEdge[], known: Set<string>): Map<string, number> {
  const reverse = reverseAdjacency(edges);
  const distance = new Map<string, number>(targetIds.map((id) => [id, 0]));
  const queue = [...targetIds];
  for (let head = 0; head < queue.length; head++) {
    const current = queue[head];
    for (const dep of [...(reverse.get(current) ?? [])].sort(byCodePoint)) {
      if (distance.has(dep) || !known.has(dep)) continue;
      distance.set(dep, distance.get(current)! + 1);
      queue.push(dep);
    }
  }
  return distance;
}

export function localBlastRadius(graph: GraphPayload, targetId: string): ImpactReport | null {
  const view = fileOnlyGraph(graph);
  const known = new Set(view.nodes.map((n) => n.id));
  if (!known.has(targetId)) return null;
  const target = view.nodes.find((n) => n.id === targetId);
  const distance = dependentsByDistance([targetId], view.edges, known);
  const direct = [...distance].filter(([, d]) => d === 1).map(([id]) => id).sort(byCodePoint);
  const transitive = [...distance].filter(([, d]) => d >= 2).map(([id]) => id).sort(byCodePoint);
  const churn = target?.churn_count ?? 0;
  const raw = direct.length * 20 + transitive.length * 10 + churn * 2;
  const riskScore = Math.min(100, Math.floor(raw * (target?.is_test ? 0.5 : 1)));

  const directSet = new Set(direct);
  const usage = new Map<string, Set<string>>();
  for (const e of view.edges) {
    if (e.target === targetId && directSet.has(e.source) && e.symbols?.length) {
      if (!usage.has(e.source)) usage.set(e.source, new Set());
      e.symbols.forEach((s) => usage.get(e.source)!.add(s));
    }
  }
  const directSymbolUsage: Record<string, string[]> = {};
  for (const source of [...usage.keys()].sort(byCodePoint)) directSymbolUsage[source] = [...usage.get(source)!].sort(byCodePoint);

  let notes = `${direct.length} direct and ${transitive.length} transitive dependents found in the parsed dependency graph.`;
  const used = new Set(Object.values(directSymbolUsage).flat());
  if (used.size) notes += ` ${used.size} of its symbols are referenced by direct dependents.`;
  if (churn) notes += ` Changed in ${churn} recent commits.`;
  if (target?.is_test) notes += " Marked as a test file; the score is halved.";
  if (graph.cycles.some((c) => c.nodes.includes(targetId))) notes += " Target is part of a circular dependency.";

  return {
    target_id: targetId,
    direct_impacts: direct,
    transitive_impacts: transitive,
    risk_score: riskScore,
    notes,
    direct_symbol_usage: directSymbolUsage,
  };
}

// ---------------------------------------------------------------- refactoring waves

export interface WaveGroup {
  files: string[];
  cycle: boolean; // files in a circular dependency: must change together
}

/**
 * Dependency-first topological waves over the cycle-condensed graph. Every group in wave k depends
 * only on groups in earlier waves, so groups inside one wave can be refactored in parallel PRs.
 */
export function refactoringWaves(graph: GraphPayload): WaveGroup[][] {
  graph = fileOnlyGraph(graph);
  const known = new Set(graph.nodes.map((n) => n.id));
  const groupOf = new Map<string, string>(graph.nodes.map((n) => [n.id, n.id]));
  const members = new Map<string, string[]>(graph.nodes.map((n) => [n.id, [n.id]]));
  for (const cycle of graph.cycles) {
    if (cycle.nodes.length < 2) continue;
    const key = [...cycle.nodes].sort(byCodePoint)[0];
    for (const id of cycle.nodes) {
      members.delete(id);
      groupOf.set(id, key);
    }
    members.set(key, [...cycle.nodes].sort(byCodePoint));
  }
  const deps = new Map<string, Set<string>>([...members.keys()].map((g) => [g, new Set()]));
  for (const e of graph.edges) {
    if (!known.has(e.source) || !known.has(e.target)) continue;
    const a = groupOf.get(e.source)!;
    const b = groupOf.get(e.target)!;
    if (a !== b) deps.get(a)!.add(b);
  }
  const waves: WaveGroup[][] = [];
  const placed = new Set<string>();
  const remaining = new Set(deps.keys());
  while (remaining.size) {
    let ready = [...remaining].filter((g) => [...deps.get(g)!].every((d) => placed.has(d))).sort(byCodePoint);
    if (!ready.length) ready = [...remaining].sort(byCodePoint); // unreachable after condensation
    waves.push(ready.map((g) => ({ files: members.get(g)!, cycle: members.get(g)!.length > 1 })));
    ready.forEach((g) => {
      placed.add(g);
      remaining.delete(g);
    });
  }
  return waves;
}

// ---------------------------------------------------------------- cycles

function internalEdges(members: string[], edges: CodeEdge[]): CodeEdge[] {
  const set = new Set(members);
  return edges.filter((e) => e.source !== e.target && set.has(e.source) && set.has(e.target));
}

/** Shortest loop through the cycle's first member (code-point order): [A, B, ..., A]. */
export function cyclePath(cycle: CycleInfo, edges: CodeEdge[]): string[] {
  const members = [...cycle.nodes].sort(byCodePoint);
  const start = members[0];
  const adjacency = new Map<string, string[]>();
  for (const e of internalEdges(members, edges)) {
    if (!adjacency.has(e.source)) adjacency.set(e.source, []);
    adjacency.get(e.source)!.push(e.target);
  }
  adjacency.forEach((targets) => targets.sort(byCodePoint));
  const parent = new Map<string, string>();
  const queue = [start];
  const seen = new Set([start]);
  for (let head = 0; head < queue.length; head++) {
    const node = queue[head];
    for (const next of adjacency.get(node) ?? []) {
      if (next === start) {
        const path = [start];
        for (let cur: string | undefined = node; cur && cur !== start; cur = parent.get(cur)) path.splice(1, 0, cur);
        return [...path, start];
      }
      if (!seen.has(next)) {
        seen.add(next);
        parent.set(next, node);
        queue.push(next);
      }
    }
  }
  return [...members, start]; // defensive: SCCs always contain a loop through every member
}

/** Number of member files still inside some cycle (SCC of size > 1) for the given edge subset. */
function cyclicNodeCount(members: string[], edges: CodeEdge[]): number {
  const adjacency = new Map<string, string[]>(members.map((m) => [m, []]));
  edges.forEach((e) => adjacency.get(e.source)!.push(e.target));
  let index = 0;
  const idx = new Map<string, number>();
  const low = new Map<string, number>();
  const stack: string[] = [];
  const onStack = new Set<string>();
  let cyclic = 0;
  const strong = (v: string) => {
    idx.set(v, index);
    low.set(v, index++);
    stack.push(v);
    onStack.add(v);
    for (const w of adjacency.get(v)!) {
      if (!idx.has(w)) {
        strong(w);
        low.set(v, Math.min(low.get(v)!, low.get(w)!));
      } else if (onStack.has(w)) low.set(v, Math.min(low.get(v)!, idx.get(w)!));
    }
    if (low.get(v) === idx.get(v)) {
      let size = 0;
      let w: string;
      do {
        w = stack.pop()!;
        onStack.delete(w);
        size++;
      } while (w !== v);
      if (size > 1) cyclic += size;
    }
  };
  members.forEach((m) => !idx.has(m) && strong(m)); // members ≤ 50: recursion depth is safe
  return cyclic;
}

export interface CycleBreakPlan {
  /** Each of these imports, cut alone, removes the whole circular dependency. */
  singleCuts: CodeEdge[];
  /** When no single cut works: a small greedy set of imports that together break every loop. */
  cutSet: CodeEdge[];
  internalEdgeCount: number;
  /** Files still inside a cycle after applying `cutSet` (0 = the plan is verified complete). */
  remainingCyclicFiles: number;
}

export const MAX_CUTS = 12;

const easier = (a: CodeEdge, b: CodeEdge) =>
  (a.symbols?.length ?? 0) - (b.symbols?.length ?? 0) || byCodePoint(a.source, b.source) || byCodePoint(a.target, b.target);

export function cycleBreakPlan(cycle: CycleInfo, edges: CodeEdge[]): CycleBreakPlan {
  const members = [...cycle.nodes];
  const internal = internalEdges(members, edges);
  const without = (subset: CodeEdge[], cut: CodeEdge) => subset.filter((e) => e !== cut);
  const singleCuts = internal.filter((e) => cyclicNodeCount(members, without(internal, e)) === 0).sort(easier);
  const cutSet: CodeEdge[] = [];
  let remainingCyclicFiles = 0;
  if (!singleCuts.length) {
    let remaining = internal;
    while (cyclicNodeCount(members, remaining) > 0 && cutSet.length < MAX_CUTS) {
      const best = [...remaining].sort(
        (a, b) => cyclicNodeCount(members, without(remaining, a)) - cyclicNodeCount(members, without(remaining, b)) || easier(a, b),
      )[0];
      cutSet.push(best);
      remaining = without(remaining, best);
    }
    remainingCyclicFiles = cyclicNodeCount(members, remaining);
  }
  return { singleCuts, cutSet, internalEdgeCount: internal.length, remainingCyclicFiles };
}

// ---------------------------------------------------------------- hotspot

export interface Hotspot {
  id: string;
  direct: number;
  transitive: number;
  riskScore: number;
}

/**
 * The file whose change reaches the most other files (direct + transitive dependents), ties broken by
 * risk score, then direct dependents, then path. Null when no file has any dependent.
 */
export function topHotspot(graph: GraphPayload): Hotspot | null {
  let best: Hotspot | null = null;
  for (const node of graph.nodes.filter(isFileNode)) {
    const r = localBlastRadius(graph, node.id);
    if (!r) continue;
    const candidate = { id: node.id, direct: r.direct_impacts.length, transitive: r.transitive_impacts.length, riskScore: r.risk_score };
    const reach = candidate.direct + candidate.transitive;
    if (reach === 0) continue;
    const bestReach = best ? best.direct + best.transitive : -1;
    if (
      !best ||
      reach > bestReach ||
      (reach === bestReach &&
        (candidate.riskScore > best.riskScore ||
          (candidate.riskScore === best.riskScore &&
            (candidate.direct > best.direct || (candidate.direct === best.direct && byCodePoint(candidate.id, best.id) < 0)))))
    ) {
      best = candidate;
    }
  }
  return best;
}

// ---------------------------------------------------------------- symbol-level what-if

export interface SymbolImpact {
  direct: { id: string; symbols: string[] }[];
  transitive: string[];
  /** Import the file but reference none of the chosen symbol (only when a symbol is chosen). */
  notReferencing: string[];
}

/** Files affected by changing `symbol` in `fileId` (or the whole file when symbol is null). */
export function symbolImpact(graph: GraphPayload, fileId: string, symbol: string | null): SymbolImpact {
  graph = fileOnlyGraph(graph);
  const known = new Set(graph.nodes.map((n) => n.id));
  const incoming = graph.edges.filter((e) => e.target === fileId && e.source !== fileId && known.has(e.source));
  const bySource = new Map<string, Set<string>>();
  incoming.forEach((e) => {
    if (!bySource.has(e.source)) bySource.set(e.source, new Set());
    (e.symbols ?? []).forEach((s) => bySource.get(e.source)!.add(s));
  });
  const sources = [...bySource.keys()].sort(byCodePoint);
  const directIds = symbol ? sources.filter((s) => bySource.get(s)!.has(symbol)) : sources;
  const notReferencing = symbol ? sources.filter((s) => !bySource.get(s)!.has(symbol)) : [];
  const distance = dependentsByDistance(directIds, graph.edges, known);
  const skip = new Set([fileId, ...directIds]);
  const transitive = [...distance.keys()].filter((id) => !skip.has(id)).sort(byCodePoint);
  return {
    direct: directIds.map((id) => ({ id, symbols: [...bySource.get(id)!].sort(byCodePoint) })),
    transitive,
    notReferencing: notReferencing.filter((id) => !distance.has(id)),
  };
}

// ---------------------------------------------------------------- polyglot bridges

// ---------------------------------------------------------------- blast-radius score (heuristic)

/** "20 × 1 direct + 10 × 2 transitive = 40 → 40/100": the risk score with this file's actual counts. */
export function riskBreakdown(impact: ImpactReport, churn = 0, isTest = false): string {
  const direct = impact.direct_impacts.length;
  const transitive = impact.transitive_impacts.length;
  const raw = 20 * direct + 10 * transitive + 2 * churn;
  return (
    `Blast-radius score (heuristic, from the parsed graph): 20 × ${direct} direct + 10 × ${transitive} transitive` +
    `${churn ? ` + 2 × ${churn} churn` : ""} = ${raw}` +
    `${isTest ? ", halved for a test file" : ""}${raw > 100 ? ", capped at 100" : ""} → ${impact.risk_score}/100`
  );
}

// ---------------------------------------------------------------- architecture health (heuristic)

/** Penalty weights (points out of 100). Shown verbatim in the UI tooltip. */
export const HEALTH_WEIGHTS = { cycles: 50, blast: 35, bridges: 15 } as const;

export interface ArchitectureHealth {
  /** 0–100, higher is healthier. A heuristic over parsed facts, not a measured quality metric. */
  score: number;
  files: number;
  /** Files inside a circular dependency / all files. */
  cycleRatio: number;
  cycleFiles: number;
  /** Mean over files of (files reached by a change) / (other files). */
  avgBlastRatio: number;
  /** Cross-language HTTP `calls` edges / all edges. */
  bridgeRatio: number;
  bridges: number;
  edges: number;
}

/**
 * Deterministic heuristic: 100 − 50·cycleRatio − 35·avgBlastRatio − 15·bridgeRatio, rounded and
 * clamped to 0–100. Null for an empty graph.
 */
export function architectureHealth(graph: GraphPayload): ArchitectureHealth | null {
  graph = fileOnlyGraph(graph);
  const n = graph.nodes.length;
  if (n === 0) return null;
  const known = new Set(graph.nodes.map((x) => x.id));
  const cycleFiles = new Set(graph.cycles.flatMap((c) => c.nodes).filter((id) => known.has(id))).size;
  let reachSum = 0;
  if (n > 1) {
    for (const node of graph.nodes) reachSum += (dependentsByDistance([node.id], graph.edges, known).size - 1) / (n - 1);
  }
  const avgBlastRatio = n > 1 ? reachSum / n : 0;
  const bridges = bridgeEdges(graph).length;
  const edges = graph.edges.length;
  const cycleRatio = cycleFiles / n;
  const bridgeRatio = edges ? bridges / edges : 0;
  const raw =
    100 - HEALTH_WEIGHTS.cycles * cycleRatio - HEALTH_WEIGHTS.blast * avgBlastRatio - HEALTH_WEIGHTS.bridges * bridgeRatio;
  return {
    score: Math.max(0, Math.min(100, Math.round(raw))),
    files: n,
    cycleRatio,
    cycleFiles,
    avgBlastRatio,
    bridgeRatio,
    bridges,
    edges,
  };
}

const family = (lang: Language | null | undefined) => (lang === "python" ? "python" : lang ? "js" : null);

/** `calls` edges whose endpoints are in different language families (Python ⇄ TS/JS). */
export function bridgeEdges(graph: GraphPayload): CodeEdge[] {
  const lang = new Map<string, CodeNode["language"]>(graph.nodes.map((n) => [n.id, n.language]));
  return graph.edges.filter((e) => {
    if (e.relation !== "calls" || !lang.has(e.source) || !lang.has(e.target)) return false;
    const a = family(lang.get(e.source));
    const b = family(lang.get(e.target));
    return a !== null && b !== null && a !== b;
  });
}
