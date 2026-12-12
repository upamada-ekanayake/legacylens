"""V2 graph facts: function nodes and edges, test detection, churn, and the new risk formula."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app import parser
from app.graph_engine import compute_blast_radius
from app.models import CodeEdge, CodeNode
from app.parser import build_graph, is_test_path

SCRIPT = Path(__file__).resolve().parents[2] / "frontend" / "scripts" / "impact-parity.mjs"


# ---------------------------------------------------------------- function subgraph


@pytest.fixture
def treesitter(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("tree_sitter")
    monkeypatch.setattr(parser, "USE_TREESITTER", True)


def test_function_nodes_and_calls(treesitter: None) -> None:
    nodes, edges, _ = build_graph(
        {
            "src/lib.ts": "export function helper(): number { return 1; }\n"
            "export function run(): number { return helper() + other(); }\n",
            "src/other.ts": "export function other(): number { return 2; }\n",
        }
    )
    by_id = {n.id: n for n in nodes}
    assert by_id["src/lib.ts#run"].node_type == "function"
    assert by_id["src/lib.ts#run"].kind == "symbol"
    assert by_id["src/lib.ts#run"].path == "src/lib.ts"

    pairs = {(e.source, e.target, e.relation) for e in edges}
    assert ("src/lib.ts", "src/lib.ts#run", "contains") in pairs
    # same file: resolved by name
    assert ("src/lib.ts#run", "src/lib.ts#helper", "calls") in pairs
    # cross file: resolved through the only file that defines `other`
    assert ("src/lib.ts#run", "src/other.ts#other", "calls") in pairs


def test_ambiguous_function_names_stay_unresolved(treesitter: None) -> None:
    nodes, edges, _ = build_graph(
        {
            "a.ts": "export function dup(): void {}\nexport function run(): void { dup(); }\n",
            "b.ts": "export function dup(): void {}\n",
        }
    )
    ids = {n.id for n in nodes}
    assert {"a.ts#dup", "b.ts#dup"} <= ids
    assert ("a.ts#run", "b.ts#dup", "calls") not in {(e.source, e.target, e.relation) for e in edges}


def test_function_nodes_do_not_change_file_level_answers(treesitter: None) -> None:
    """A cycle of two files stays two files: function `contains`/`calls` edges are ignored."""
    nodes, edges, cycles = build_graph(
        {
            "x.ts": "import { b } from './y';\nexport function a(): void { b(); }\n",
            "y.ts": "import { a } from './x';\nexport function b(): void { a(); }\n",
        }
    )
    assert [c.nodes for c in cycles] == [["x.ts", "y.ts"]]
    report = compute_blast_radius("x.ts", nodes, edges)
    assert report.direct_impacts == ["y.ts"]
    assert all(n.node_type == "file" for n in nodes if n.id in report.direct_impacts)


# ---------------------------------------------------------------- test detection + churn


def test_test_paths_are_detected() -> None:
    for path in ("tests/test_api.py", "backend/__tests__/a.js", "src/ui.test.tsx", "src/ui.spec.js", "pkg/test_x.py"):
        assert is_test_path(path), path
    for path in ("app.py", "src/contest.py", "src/latest.ts", "docs/testing.md"):
        assert not is_test_path(path), path


def test_churn_and_is_test_reach_the_nodes() -> None:
    nodes, _, _ = build_graph(
        {"tests/test_a.py": "X = 1\n", "src/b.py": "import tests.test_a\n"},
        churn={"src/b.py": 3, "tests/test_a.py": 1},
    )
    by_id = {n.id: n for n in nodes}
    assert by_id["src/b.py"].churn_count == 3 and by_id["src/b.py"].is_test is False
    assert by_id["tests/test_a.py"].is_test is True and by_id["tests/test_a.py"].churn_count == 1
    assert by_id["src/b.py"].node_type == "file"


# ---------------------------------------------------------------- risk formula


def _risk_graph(is_test: bool) -> tuple[list[CodeNode], list[CodeEdge]]:
    nodes = [
        CodeNode(id="core", label="core", path="core.py", churn_count=5, is_test=is_test),
        CodeNode(id="d1", label="d1", path="d1.py"),
        CodeNode(id="d2", label="d2", path="d2.py"),
        CodeNode(id="t1", label="t1", path="t1.py"),
    ]
    edges = [
        CodeEdge(source="d1", target="core"),
        CodeEdge(source="d2", target="core"),
        CodeEdge(source="t1", target="d1"),
    ]
    return nodes, edges


def test_risk_formula_adds_churn_and_halves_tests() -> None:
    nodes, edges = _risk_graph(is_test=False)
    # 20*2 direct + 10*1 transitive + 2*5 churn = 60
    report = compute_blast_radius("core", nodes, edges)
    assert report.risk_score == 60
    assert "Changed in 5 recent commits." in report.notes

    nodes, edges = _risk_graph(is_test=True)
    report = compute_blast_radius("core", nodes, edges)
    assert report.risk_score == 30  # floor(60 * 0.5)
    assert "score is halved" in report.notes


def test_risk_is_capped_at_100() -> None:
    nodes = [CodeNode(id=f"n{i}", label=f"n{i}", path=f"n{i}.py") for i in range(12)]
    nodes[0].churn_count = 40
    edges = [CodeEdge(source=f"n{i}", target="n0") for i in range(1, 12)]
    assert compute_blast_radius("n0", nodes, edges).risk_score == 100


def _node_bin() -> str | None:
    node = os.getenv("LEGACYLENS_NODE") or shutil.which("node")
    if not node:
        return None
    try:
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.(\d+)", version.strip())
    return None if not m or (int(m.group(1)), int(m.group(2))) < (22, 18) else node


@pytest.mark.parametrize("is_test,expected", [(False, 60), (True, 30)])
def test_browser_risk_formula_matches_engine(is_test: bool, expected: int) -> None:
    """Gate 5: run frontend/lib/graphAlgo.ts on the same nodes and compare the report."""
    node = _node_bin()
    if node is None:
        pytest.skip("Node >= 22.18 not available (set LEGACYLENS_NODE)")
    nodes, edges = _risk_graph(is_test)
    graph = {
        "source_type": "github",
        "repo_name": "t/risk",
        "truncated": False,
        "truncation_notice": None,
        "nodes": [n.model_dump(mode="json") for n in nodes],
        "edges": [e.model_dump(mode="json") for e in edges],
        "cycles": [],
    }
    proc = subprocess.run(
        [node, str(SCRIPT)], input=json.dumps(graph), capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    browser = json.loads(proc.stdout)["core"]
    engine = compute_blast_radius("core", nodes, edges).model_dump(mode="json")
    assert browser == engine
    assert browser["risk_score"] == expected
