import math
from collections import defaultdict, deque
from typing import Iterable, Optional

from .models import CodeEdge, CodeNode, CycleInfo, FlowPath, FlowStep, ImpactReport


def _reverse_adjacency(edges: Iterable[CodeEdge]) -> dict[str, set[str]]:
    """Map each node to the set of nodes that depend on it (edge source -> target means source depends on target)."""
    reverse: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        reverse[edge.target].add(edge.source)
    return reverse


def file_view(
    nodes: Iterable[CodeNode], edges: Iterable[CodeEdge]
) -> tuple[list[CodeNode], list[CodeEdge]]:
    """Keep only file nodes: functions, database tables and config keys are not dependent files."""
    node_list = list(nodes)
    file_nodes = [n for n in node_list if n.node_type == "file"]
    file_ids = {n.id for n in file_nodes}
    file_edges = [e for e in edges if e.source in file_ids and e.target in file_ids]
    return file_nodes, file_edges


def find_cycles(nodes: Iterable[CodeNode], edges: Iterable[CodeEdge]) -> list[CycleInfo]:
    """Find circular dependencies using an iterative Tarjan SCC (no recursion, so deep graphs are safe)."""
    nodes, edges = file_view(nodes, edges)
    node_ids = sorted({n.id for n in nodes})
    known = set(node_ids)
    adjacency: dict[str, list[str]] = defaultdict(list)
    self_loops: set[str] = set()
    for edge in edges:
        if edge.source not in known or edge.target not in known:
            continue
        if edge.source == edge.target:
            self_loops.add(edge.source)
        adjacency[edge.source].append(edge.target)
    for targets in adjacency.values():
        targets.sort()

    index_of: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    counter = 0
    components: list[list[str]] = []

    for root in node_ids:
        if root in index_of:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            node, child_pos = work.pop()
            if child_pos == 0:
                index_of[node] = lowlink[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            children = adjacency.get(node, [])
            descended = False
            for pos in range(child_pos, len(children)):
                child = children[pos]
                if child not in index_of:
                    work.append((node, pos + 1))
                    work.append((child, 0))
                    descended = True
                    break
                if child in on_stack:
                    lowlink[node] = min(lowlink[node], index_of[child])
            if descended:
                continue
            if lowlink[node] == index_of[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(component)
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[node])

    cycles: list[CycleInfo] = []
    for component in components:
        members = sorted(component)
        if len(members) > 1:
            cycles.append(
                CycleInfo(
                    nodes=members,
                    description=f"Circular dependency between {len(members)} files: {', '.join(members)}",
                )
            )
        elif members[0] in self_loops:
            cycles.append(CycleInfo(nodes=members, description=f"{members[0]} depends on itself"))
    cycles.sort(key=lambda c: c.nodes)
    return cycles


FLOW_MAX_STEPS = 12
_DB_TARGETS = {"database", "databases", "db", "table", "tables", "db_table"}
_CONFIG_TARGETS = {"config", "configs", "env", "environment", "config_key"}


def flow_targets(nodes: Iterable[CodeNode], target: str) -> set[str]:
    """Nodes that answer `target`: a node id, a node_type, a label, or a friendly word like "database"."""
    key = target.strip()
    lower = key.lower()
    node_list = list(nodes)
    if lower in _DB_TARGETS:
        return {n.id for n in node_list if n.node_type == "db_table"}
    if lower in _CONFIG_TARGETS:
        return {n.id for n in node_list if n.node_type == "config_key"}
    return {n.id for n in node_list if n.node_type == lower or n.label == key or n.id == key}


def find_flow_path(
    nodes: Iterable[CodeNode], edges: Iterable[CodeEdge], start_id: str, target: str, max_steps: int = FLOW_MAX_STEPS
) -> Optional[FlowPath]:
    """Shortest path from `start_id` to any node that matches `target`, by BFS over every relation.

    The walk is undirected: `imports`/`calls` point from dependent to dependency, while `contains`
    points from a file to its functions, so direction alone cannot describe a flow. Function and
    external-dependency nodes are included, which is how a UI file reaches a `db_table`.
    """
    node_list = list(nodes)
    by_id = {n.id: n for n in node_list}
    if start_id not in by_id:
        return None
    targets = flow_targets(node_list, target)
    if not targets:
        return None

    adjacency: dict[str, list[tuple[str, str]]] = {}
    for edge in edges:
        if edge.source == edge.target or edge.source not in by_id or edge.target not in by_id:
            continue
        adjacency.setdefault(edge.source, []).append((edge.target, edge.relation))
        adjacency.setdefault(edge.target, []).append((edge.source, edge.relation))

    found: Optional[str] = start_id if start_id in targets else None
    parent: dict[str, tuple[str, str]] = {}
    depth = {start_id: 0}
    queue = [start_id]
    for current in queue:
        if found is not None or depth[current] >= max(1, max_steps):
            break
        for nxt, relation in sorted(adjacency.get(current, [])):
            if nxt in depth:
                continue
            depth[nxt] = depth[current] + 1
            parent[nxt] = (current, relation)
            if nxt in targets:
                found = nxt
                break
            queue.append(nxt)
    if found is None:
        return None

    chain = [found]
    relations: list[str] = []
    while chain[-1] != start_id:
        previous, relation = parent[chain[-1]]
        relations.append(relation)
        chain.append(previous)
    chain.reverse()
    relations.reverse()

    steps: list[FlowStep] = []
    for index, node_id in enumerate(chain):
        node = by_id[node_id]
        steps.append(
            FlowStep(
                id=node.id,
                label=node.label,
                node_type=node.node_type,
                path=node.path,
                start_line=node.start_line,
                via=relations[index - 1] if index else None,
            )
        )
    return FlowPath(
        start_id=start_id,
        target_id=found,
        steps=steps,
        note=f"Shortest path in the parsed graph ({len(steps)} steps, {len(steps) - 1} edges). Runtime conditions are not modelled.",
    )


def compute_blast_radius(
    target_id: str,
    nodes: Iterable[CodeNode],
    edges: Iterable[CodeEdge],
) -> ImpactReport:
    """Direct dependents are 1 hop away; transitive dependents are 2+ hops. Cycle-safe via a visited set."""
    all_ids = {n.id for n in nodes}
    if target_id not in all_ids:
        raise KeyError(target_id)
    node_list, edge_list = file_view(nodes, edges)
    known = {n.id for n in node_list}
    if target_id not in known:
        # A function node has no file-level dependents; report that instead of failing.
        return ImpactReport(target_id=target_id, notes="Function-level node: see its file for file-level dependents.")
    target = next(n for n in node_list if n.id == target_id)

    reverse = _reverse_adjacency(edge_list)
    distance: dict[str, int] = {target_id: 0}
    queue: deque[str] = deque([target_id])
    while queue:
        current = queue.popleft()
        for dependent in sorted(reverse.get(current, ())):
            if dependent in distance or dependent not in known:
                continue
            distance[dependent] = distance[current] + 1
            queue.append(dependent)

    direct = sorted(n for n, d in distance.items() if d == 1)
    transitive = sorted(n for n, d in distance.items() if d >= 2)
    # Heuristic (not a measured metric): 20 per direct + 10 per transitive dependent + 2 per recent
    # commit, halved for a test file, capped at 100.
    raw = len(direct) * 20 + len(transitive) * 10 + target.churn_count * 2
    risk_score = min(100, math.floor(raw * (0.5 if target.is_test else 1)))

    direct_set = set(direct)
    usage: dict[str, set[str]] = defaultdict(set)
    for edge in edge_list:
        if edge.target == target_id and edge.source in direct_set and edge.symbols:
            usage[edge.source].update(edge.symbols)
    direct_symbol_usage = {source: sorted(names) for source, names in sorted(usage.items())}

    notes = f"{len(direct)} direct and {len(transitive)} transitive dependents found in the parsed dependency graph."
    if direct_symbol_usage:
        used = sorted({name for names in direct_symbol_usage.values() for name in names})
        notes += f" {len(used)} of its symbols are referenced by direct dependents."
    if target.churn_count:
        notes += f" Changed in {target.churn_count} recent commits."
    if target.is_test:
        notes += " Marked as a test file; the score is halved."
    in_cycle = [c for c in find_cycles(node_list, edge_list) if target_id in c.nodes]
    if in_cycle:
        notes += " Target is part of a circular dependency."

    return ImpactReport(
        target_id=target_id,
        direct_impacts=direct,
        transitive_impacts=transitive,
        risk_score=risk_score,
        notes=notes,
        direct_symbol_usage=direct_symbol_usage,
    )


def dependency_order(nodes: Iterable[CodeNode], edges: Iterable[CodeEdge]) -> list[list[str]]:
    """Dependency-first refactoring order: each step only depends on earlier steps.

    Circular dependencies are collapsed into one multi-file step (they must change together).
    Deterministic: ties are broken by path.
    """
    node_list, edge_list = file_view(nodes, edges)
    known = {n.id for n in node_list}
    group_of: dict[str, str] = {n.id: n.id for n in node_list}
    members: dict[str, list[str]] = {n.id: [n.id] for n in node_list}
    for cycle in find_cycles(node_list, edge_list):
        if len(cycle.nodes) < 2:
            continue
        key = cycle.nodes[0]
        for node_id in cycle.nodes:
            members.pop(node_id, None)
            group_of[node_id] = key
        members[key] = list(cycle.nodes)

    deps: dict[str, set[str]] = {g: set() for g in members}
    for edge in edge_list:
        if edge.source in known and edge.target in known:
            a, b = group_of[edge.source], group_of[edge.target]
            if a != b:
                deps[a].add(b)  # a depends on b, so b comes first

    order: list[list[str]] = []
    placed: set[str] = set()
    remaining = set(deps)
    while remaining:
        ready = sorted(g for g in remaining if deps[g] <= placed)
        if not ready:  # cannot happen after condensation; stay safe
            ready = sorted(remaining)
        for group in ready:
            order.append(sorted(members[group]))
            placed.add(group)
            remaining.discard(group)
    return order


def assign_risk_levels(nodes: list[CodeNode], edges: Iterable[CodeEdge]) -> None:
    """Set risk_level from fan-in (how many files depend on the node). Mutates nodes in place."""
    file_nodes, file_edges = file_view(nodes, edges)
    fan_in = {nid: len(deps) for nid, deps in _reverse_adjacency(file_edges).items()}
    for node in file_nodes:
        count = fan_in.get(node.id, 0)
        node.risk_level = "high" if count >= 3 else "medium" if count >= 1 else "low"
