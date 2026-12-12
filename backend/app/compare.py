"""Public-API breaking-change check between two saved graphs.

Pure function, no database: the endpoint loads both snapshots and passes them here. A symbol counts as
removed when the file no longer exports it (deleted, renamed, or made private). Its importers are read
from the *old* graph, because the new graph no longer resolves the name — that is the point.
"""

from __future__ import annotations

from .models import CodeNode, CompareChange, CompareReport, GraphPayload


def _exports(node: CodeNode) -> set[str]:
    return {s.name for s in node.symbols if s.exported and s.kind != "route"}


def compare_snapshots(from_graph: GraphPayload, to_graph: GraphPayload, from_sha: str, to_sha: str) -> CompareReport:
    from_files = {n.path: n for n in from_graph.nodes if n.node_type == "file"}
    to_files = {n.path: n for n in to_graph.nodes if n.node_type == "file"}

    changes: list[CompareChange] = []
    for path in sorted(from_files):
        before = _exports(from_files[path])
        after = _exports(to_files[path]) if path in to_files else set()
        for name in sorted(before - after):
            importers = sorted(
                {
                    e.source
                    for e in from_graph.edges
                    if e.target == path and name in e.symbols and e.source != path
                }
            )
            changes.append(CompareChange(removed_symbol=name, defined_in=path, broken_importers=importers))

    remaining = sum(len(c.broken_importers) for c in changes)
    note = (
        f"{len(changes)} exported symbol{'s' if len(changes) != 1 else ''} removed or no longer exported; "
        f"{remaining} importer{'s' if remaining != 1 else ''} still referenced them at {from_sha[:12]}."
        if changes
        else "No exported symbol was removed."
    )
    return CompareReport(from_sha=from_sha, to_sha=to_sha, changes=changes, note=note)
