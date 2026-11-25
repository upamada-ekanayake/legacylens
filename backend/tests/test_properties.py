"""Property-based tests (Hypothesis) for the graph engine and parser.

Each property is checked against a brute-force reference on randomly generated graphs and repos,
including cycles, self-loops and edges that point at files outside the analyzed set. The property
numbers match "Correctness properties" in .kiro/specs/legacylens-mvp/design.md.
"""

import json
import subprocess
from collections import defaultdict

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.graph_engine import compute_blast_radius, dependency_order, find_cycles
from app.models import CodeEdge, CodeNode, GraphPayload
from app.parser import build_graph, route_matches, strip_js_comments
from tests.test_impact_parity import SCRIPT as PARITY_SCRIPT
from tests.test_impact_parity import _node as node_binary

GHOST = "ghost/outside.py"  # an edge endpoint that is not an analyzed file
NAMES = st.sampled_from(["load", "save", "Config", "parse", "User", "run"])


def _file_node(node_id: str) -> CodeNode:
    return CodeNode(id=node_id, label=node_id, kind="file", path=node_id, summary="", risk_level="low")


@st.composite
def graphs(draw: st.DrawFn, max_nodes: int = 9) -> tuple[list[CodeNode], list[CodeEdge]]:
    n = draw(st.integers(min_value=1, max_value=max_nodes))
    ids = [f"pkg/m{i}.py" for i in range(n)]
    endpoint = st.sampled_from(ids + [GHOST])
    pairs = draw(st.lists(st.tuples(endpoint, endpoint), max_size=n * 3))
    edges = [
        CodeEdge(source=a, target=b, relation="imports", symbols=sorted(set(draw(st.lists(NAMES, max_size=2)))))
        for a, b in pairs
    ]
    return [_file_node(i) for i in ids], edges


def _reachability(ids: list[str], edges: list[CodeEdge]) -> dict[str, set[str]]:
    """reach[a] = files a depends on, directly or transitively (Floyd-Warshall style closure)."""
    known = set(ids)
    reach = {i: set() for i in ids}
    for e in edges:
        if e.source in known and e.target in known:
            reach[e.source].add(e.target)
    for k in ids:
        for i in ids:
            if k in reach[i]:
                reach[i] |= reach[k]
    return reach


# Property 1. Validates: Requirements US-2 (direct = 1 hop, transitive = 2+ hops, cycle-safe).
@given(graphs())
def test_blast_radius_matches_brute_force_reachability(graph: tuple[list[CodeNode], list[CodeEdge]]) -> None:
    nodes, edges = graph
    ids = [n.id for n in nodes]
    reach = _reachability(ids, edges)
    known = set(ids)
    for target in ids:
        report = compute_blast_radius(target, nodes, edges)
        direct = {e.source for e in edges if e.target == target and e.source in known and e.source != target}
        affected = {i for i in ids if i != target and target in reach[i]}
        assert set(report.direct_impacts) == direct
        assert set(report.transitive_impacts) == affected - direct
        assert target not in report.direct_impacts + report.transitive_impacts
        assert GHOST not in report.direct_impacts + report.transitive_impacts  # never invents a file
        assert report.risk_score == min(100, 20 * len(direct) + 10 * len(affected - direct))
        assert report.direct_impacts == sorted(report.direct_impacts)
        assert report.transitive_impacts == sorted(report.transitive_impacts)
        # usage only lists symbols that a direct dependent's edge to the target actually carries
        for source, names in report.direct_symbol_usage.items():
            carried = {s for e in edges if e.source == source and e.target == target for s in e.symbols or []}
            assert source in direct and set(names) <= carried


# Property 2. Validates: Requirements US-2 (circular imports detected, never an infinite loop).
@given(graphs())
def test_cycles_are_exactly_the_strongly_connected_components(graph: tuple[list[CodeNode], list[CodeEdge]]) -> None:
    nodes, edges = graph
    ids = [n.id for n in nodes]
    reach = _reachability(ids, edges)
    expected: set[tuple[str, ...]] = set()
    for i in ids:
        members = tuple(sorted({i} | {j for j in ids if j in reach[i] and i in reach[j]}))
        if len(members) > 1 or i in reach[i]:  # a 1-file component only counts with a self-loop
            expected.add(members)
    cycles = find_cycles(nodes, edges)
    assert {tuple(c.nodes) for c in cycles} == expected
    seen = [m for c in cycles for m in c.nodes]
    assert len(seen) == len(set(seen))  # each file is in at most one cycle
    assert [c.nodes for c in cycles] == sorted(c.nodes for c in cycles)


# Property 3. Validates: design.md "Safe refactoring order" (dependencies first, cycles as one step).
@given(graphs())
def test_dependency_order_puts_every_dependency_first(graph: tuple[list[CodeNode], list[CodeEdge]]) -> None:
    nodes, edges = graph
    order = dependency_order(nodes, edges)
    step_of = {node_id: step for step, group in enumerate(order) for node_id in group}
    assert sorted(step_of) == sorted(n.id for n in nodes) and sum(map(len, order)) == len(nodes)
    for cycle in find_cycles(nodes, edges):
        assert len({step_of[m] for m in cycle.nodes}) == 1
    for e in edges:
        if e.source in step_of and e.target in step_of:
            assert step_of[e.target] <= step_of[e.source]


# Property 4. Validates: Requirements US-2 (symbol references only when the name is defined in the target).
@st.composite
def python_repos(draw: st.DrawFn) -> dict[str, str]:
    n = draw(st.integers(min_value=2, max_value=5))
    files: dict[str, str] = {"pkg/__init__.py": ""}
    for i in range(n):
        defined = sorted(set(draw(st.lists(NAMES, max_size=3))))
        lines = []
        for _ in range(draw(st.integers(min_value=0, max_value=3))):
            j = draw(st.integers(min_value=0, max_value=n))  # j == n: a module that does not exist
            wanted = sorted(set(draw(st.lists(NAMES, min_size=1, max_size=2))))
            lines.append(f"from pkg.m{j} import {', '.join(wanted)}")
        lines += [f"def {name}():\n    return {i}" if name[0].islower() else f"class {name}:\n    pass" for name in defined]
        files[f"pkg/m{i}.py"] = "\n".join(lines) + "\n"
    return files


@settings(suppress_health_check=[HealthCheck.too_slow])
@given(python_repos())
def test_parser_never_fabricates_files_or_symbols(files: dict[str, str]) -> None:
    nodes, edges, cycles = build_graph(files)
    ids = {n.id for n in nodes}
    assert ids == set(files)
    defined = {n.id: {s.name for s in n.symbols or []} for n in nodes}
    for e in edges:
        assert e.source in ids and e.target in ids and e.source != e.target
        assert set(e.symbols or []) <= defined[e.target], (e, defined[e.target])
    assert [c.nodes for c in cycles] == [c.nodes for c in find_cycles(nodes, edges)]


# Property 5. Validates: Requirements US-2 (HTTP calls edges: wildcards, at least one literal segment).
SEGMENT = st.sampled_from(["api", "items", "users", "v1", "checkout"])
PARAM = st.sampled_from(["{id}", "<int:id>", ":id"])


@given(st.lists(st.one_of(SEGMENT, PARAM), min_size=1, max_size=4))
def test_route_matching_is_reflexive_and_needs_a_literal(segments: list[str]) -> None:
    path = "/" + "/".join(segments)
    has_literal = any(not s.startswith(("{", "<", ":")) for s in segments)
    assert route_matches(path, path) is has_literal
    assert route_matches(path, path + "/extra") is False  # different segment counts never match
    client = "/" + "/".join("${x}" if s.startswith(("{", "<", ":")) else s for s in segments)
    assert route_matches(path, client.replace("${x}", "{}")) is has_literal


# Property 6. Validates: Requirements US-2 (symbol line numbers stay real after comment stripping).
CODE = st.text(alphabet="ab ;=()\n", max_size=12)
COMMENT_TEXT = st.text(alphabet="xy */\n", max_size=10)


@given(st.lists(st.tuples(CODE, st.sampled_from(["line", "block", "string"]), COMMENT_TEXT), max_size=5), CODE)
def test_comment_stripping_keeps_lines_and_string_contents(parts: list[tuple[str, str, str]], tail: str) -> None:
    src, strings = "", []
    for code, kind, text in parts:
        if kind == "line":
            src += code + "//" + text.replace("\n", " ") + "\n"
        elif kind == "block":
            src += code + "/*" + text.replace("*/", "") + "*/"
        else:
            literal = '"' + text.replace("\n", " ").replace('"', "") + '"'
            strings.append(literal)
            src += code + literal
    src += tail
    out = strip_js_comments(src)
    assert out.count("\n") == src.count("\n")
    for literal in strings:
        assert literal in out


# Property 7. Validates: design.md "Instant first paint" (in-browser blast radius == engine).
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(graphs(max_nodes=7))
def test_browser_blast_radius_equals_engine_on_random_graphs(graph: tuple[list[CodeNode], list[CodeEdge]]) -> None:
    node = node_binary()
    if node is None:
        return  # Node >= 22.18 unavailable: covered by the skip in test_impact_parity.py
    nodes, edges = graph
    known = {n.id for n in nodes}
    cycles = find_cycles(nodes, edges)
    payload = GraphPayload(
        source_type="github",
        repo_name="pbt/random",
        nodes=nodes,
        edges=[e for e in edges if e.source in known and e.target in known],  # the API only ever sends parsed edges
        cycles=cycles,
    )
    proc = subprocess.run(
        [node, str(PARITY_SCRIPT)], input=payload.model_dump_json(), capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    browser = json.loads(proc.stdout)
    by_id: dict[str, dict] = defaultdict(dict, browser)
    for n in nodes:
        assert by_id[n.id] == compute_blast_radius(n.id, payload.nodes, payload.edges).model_dump(), n.id
