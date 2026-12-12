"""V5 "Start Here" data: the riskiest files, active cycles and likely entry points of a repo.

Everything comes from the parsed graph, so the dashboard is deterministic and cheap. "Entry point" is
a heuristic: a file that many other files import, with few symbols of its own.
"""

from __future__ import annotations

from .graph_engine import compute_blast_radius
from .models import GraphPayload

MAX_RISKY = 5
MAX_CYCLES = 3
MAX_ENTRY_POINTS = 5


def get_onboarding_summary(graph: GraphPayload) -> dict[str, object]:
    files = [n for n in graph.nodes if n.node_type == "file"]
    known = {n.id for n in files}

    risky: list[dict[str, object]] = []
    for node in files:
        impact = compute_blast_radius(node.id, graph.nodes, graph.edges)
        risky.append(
            {
                "path": node.id,
                "risk_score": impact.risk_score,
                "direct": len(impact.direct_impacts),
                "transitive": len(impact.transitive_impacts),
                "churn": node.churn_count,
                "is_test": node.is_test,
                "language": node.language,
            }
        )
    riskiest = sorted(risky, key=lambda item: (-int(item["risk_score"]), str(item["path"])))[:MAX_RISKY]

    cycles = [
        {"files": list(cycle.nodes), "description": cycle.description}
        for cycle in graph.cycles[:MAX_CYCLES]
    ]

    fan_in: dict[str, int] = {}
    for edge in graph.edges:
        if edge.source == edge.target or edge.target not in known:
            continue
        if edge.relation not in ("imports", "calls"):
            continue
        fan_in[edge.target] = fan_in.get(edge.target, 0) + 1
    symbols = {n.id: len(n.symbols) for n in files}
    entry_points = [
        {"path": path, "imported_by": count, "symbols": symbols.get(path, 0)}
        for path, count in sorted(fan_in.items(), key=lambda kv: (-kv[1], symbols.get(kv[0], 0), kv[0]))
        if count > 0
    ][:MAX_ENTRY_POINTS]

    return {
        "files": len(files),
        "riskiest": riskiest,
        "cycles": cycles,
        "entry_points": entry_points,
        "note": "Heuristic from the parsed graph: risk is the blast-radius score, an entry point is a file many others import.",
    }
