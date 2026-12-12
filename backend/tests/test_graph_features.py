"""Frontend graph features run on real parser output (frontend/lib/*.ts via Node type stripping):

- the Cycle Breaker refactor template is a patch that `git apply` accepts, that removes the loop when
  re-parsed, and (for Python) still imports and runs;
- AI-written patches are only accepted when they touch parsed files;
- the Mermaid export and the architecture health heuristic match the parsed graph.

Skips without Node >= 22.18 (set LEGACYLENS_NODE) or git.
"""

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import app.parser as parser_module
from app.graph_engine import compute_blast_radius
from app.models import GraphPayload
from app.parser import build_graph
from app.sample_data import get_sample_graph
from tests.test_impact_parity import _node

SCRIPT = Path(__file__).resolve().parents[2] / "frontend" / "scripts" / "graph-features.mjs"

PY_REPO = {
    "pkg/__init__.py": "",
    "pkg/models.py": (
        '"""Domain models."""\n'
        "from pkg.service import run\n"
        "\n"
        "\n"
        "class User:\n"
        "    def __init__(self, name):\n"
        "        self.name = name\n"
        "\n"
        "\n"
        "def make_user(name):\n"
        "    return User(name)\n"
        "\n"
        "\n"
        "def go():\n"
        "    return run()\n"
    ),
    "pkg/service.py": (
        '"""Service layer."""\n'
        "from pkg.models import User, make_user\n"
        "\n"
        "\n"
        "@staticmethod\n"
        "def _unused():\n"
        "    return None\n"
        "\n"
        "\n"
        "def run():\n"
        "    return 42\n"
        "\n"
        "\n"
        "def build():\n"
        '    return make_user("ada") if User else None\n'
    ),
}

TS_REPO = {
    "src/a.ts": (
        'import { helper } from "@/b";\n'
        "\n"
        "export interface Config {\n"
        "  name: string;\n"
        "}\n"
        "\n"
        "export function useA(): string {\n"
        "  return helper();\n"
        "}\n"
    ),
    "src/b.ts": (
        'import type { Config } from "./a";\n'
        "\n"
        "export function helper(): string {\n"
        '  return "x";\n'
        "}\n"
        "\n"
        'export const defaults: Config = { name: "d" };\n'
    ),
}


def _graph(files: dict[str, str]) -> GraphPayload:
    nodes, edges, cycles = build_graph(files)
    return GraphPayload(source_type="github", repo_name="t/repo", nodes=nodes, edges=edges, cycles=cycles)


def _run(graph: GraphPayload, impact_target: str | None = None, ai_answers: list[str] | None = None) -> dict:
    node = _node()
    if node is None or not SCRIPT.exists():
        pytest.skip("Node >= 22.18 not available (set LEGACYLENS_NODE)")
    payload = {"graph": json.loads(graph.model_dump_json()), "impactTarget": impact_target, "aiAnswers": ai_answers or []}
    proc = subprocess.run(
        [node, str(SCRIPT)], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _apply(tmp_path: Path, files: dict[str, str], patch: str) -> dict[str, str]:
    """Write `files`, `git apply` the patch (check first), return the resulting supported files."""
    if not shutil.which("git"):
        pytest.skip("git not available")
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode())
    (tmp_path / "change.patch").write_bytes(patch.encode())
    git = ["git", "-c", "core.autocrlf=false", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True)
    check = subprocess.run([*git, "apply", "--check", "change.patch"], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr + "\n" + patch
    subprocess.run([*git, "apply", "change.patch"], check=True)
    out = {}
    for p in tmp_path.rglob("*"):
        rel = p.relative_to(tmp_path).as_posix()
        if p.is_file() and not rel.startswith(".git/") and rel != "change.patch":
            out[rel] = p.read_bytes().decode()
    return out


@pytest.mark.parametrize("files", [PY_REPO, TS_REPO], ids=["python", "typescript"])
def test_refactor_template_applies_and_breaks_the_cycle(tmp_path: Path, files: dict[str, str]) -> None:
    graph = _graph(files)
    assert len(graph.cycles) == 1
    template = _run(graph)["template"]
    assert template["ok"], template

    after = _apply(tmp_path, files, template["patch"])
    assert template["newFile"] in after
    reparsed = _graph(after)
    assert reparsed.cycles == [], [c.nodes for c in reparsed.cycles]
    # moved definitions are copied verbatim, never invented
    original = "".join(files.values())
    for name in template["moved"]:
        assert name in original
    new_body = after[template["newFile"]].splitlines()[2:]
    assert all(line in original.splitlines() for line in new_body if line.strip())


def test_python_template_result_still_imports_and_runs(tmp_path: Path) -> None:
    template = _run(_graph(PY_REPO))["template"]
    _apply(tmp_path, PY_REPO, template["patch"])
    proc = subprocess.run(
        [sys.executable, "-c", "import pkg.models as m, pkg.service as s; assert m.go() == 42; assert s.build().name == 'ada'; assert s.run is m.run"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr


def test_ai_patches_must_match_parsed_files_and_lines() -> None:
    graph = _graph(PY_REPO)
    real = "from pkg.service import run"  # line 2 of pkg/models.py
    good = (
        "Here:\n```diff\n--- a/pkg/models.py\n+++ b/pkg/models.py\n@@ -1,3 +1,3 @@\n"
        ' """Domain models."""\n-' + real + "\n+from pkg.models_contracts import run\n \n```\nDone."
    )
    invented_file = "```diff\n--- a/pkg/invented.py\n+++ b/pkg/invented.py\n@@ -1 +1 @@\n-x\n+y\n```"
    invented_line = "```diff\n--- a/pkg/models.py\n+++ b/pkg/models.py\n@@ -1 +1 @@\n-from pkg.ghost import Phantom\n+y\n```"
    invented_context = "```diff\n--- a/pkg/models.py\n+++ b/pkg/models.py\n@@ -1,2 +1,2 @@\n def imaginary():\n-" + real + "\n+z\n```"
    new_file = "```diff\n--- /dev/null\n+++ b/pkg/models_contracts.py\n@@ -0,0 +1 @@\n+def run():\n```"
    prose = "Move `run` into a new module."
    checks = _run(graph, ai_answers=[good, invented_file, invented_line, invented_context, new_file, prose])["aiChecks"]
    assert checks[0]["ok"] is True, checks[0]
    assert checks[1]["ok"] is False and "pkg/invented.py" in checks[1]["reason"]
    assert checks[2]["ok"] is False and "not in the parsed source of pkg/models.py" in checks[2]["reason"]
    assert checks[3]["ok"] is False and "def imaginary()" in checks[3]["reason"]
    assert checks[4]["ok"] is False and "pkg/models_contracts.py" in checks[4]["reason"]  # not the proposed new file
    assert checks[5]["ok"] is False


def _file_only(graph):  # noqa: ANN001, ANN201 - keeps the V1 file-level expectations in these tests
    """The UI only ever draws file nodes, so exports and health are checked on that view."""
    from app.graph_engine import file_view

    nodes, edges = file_view(graph.nodes, graph.edges)
    return graph.model_copy(update={"nodes": nodes, "edges": edges})


def test_mermaid_export_reflects_the_parsed_graph() -> None:
    sample = _file_only(get_sample_graph())
    mermaid = _run(sample, impact_target="backend/auth.py")["mermaid"]
    lines = mermaid.splitlines()
    assert lines[0] == "```mermaid" and lines[2] == "flowchart LR" and lines[-1] == "```"
    assert 'subgraph g0["backend/"]' in mermaid and 'subgraph g1["frontend/"]' in mermaid
    ids = sorted(n.id for n in sample.nodes)
    key = {nid: f"n{i}" for i, nid in enumerate(ids)}
    arrows = [line for line in lines if ("-->" in line or "-.->" in line) and not line.lstrip().startswith("%%")]
    assert len(arrows) == len(sample.edges)
    for e in sample.edges:
        assert any(line.strip().startswith(f"{key[e.source]} ") and line.strip().endswith(f" {key[e.target]}") for line in arrows)
    assert f"class {key['backend/auth.py']} seed" in mermaid
    assert f"class {key['backend/routes.py']} direct" in mermaid

    cyclic = _run(_graph(PY_REPO))["mermaid"]
    assert cyclic.count("-.->|cycle|") == 2 and "linkStyle 0,1 stroke:#e11d48" in cyclic


def test_architecture_health_matches_the_documented_formula() -> None:
    for graph in (_file_only(get_sample_graph()), _graph(PY_REPO), _graph(TS_REPO)):
        health = _run(graph)["health"]
        n = len(graph.nodes)
        cyclic = {x for c in graph.cycles for x in c.nodes}
        reach = [
            len((r := compute_blast_radius(x.id, graph.nodes, graph.edges)).direct_impacts) + len(r.transitive_impacts)
            for x in graph.nodes
        ]
        avg = sum(r / (n - 1) for r in reach) / n
        langs = {x.id: x.language for x in graph.nodes}
        fam = lambda lang: None if lang is None else ("py" if lang == "python" else "js")  # noqa: E731
        bridges = sum(
            1 for e in graph.edges if e.relation == "calls" and None not in (fam(langs[e.source]), fam(langs[e.target])) and fam(langs[e.source]) != fam(langs[e.target])
        )
        # Math.round semantics (half up), not Python's banker's rounding: the sample scores exactly 80.5 -> 81
        expected = math.floor(0.5 + 100 - 50 * len(cyclic) / n - 35 * avg - 15 * (bridges / len(graph.edges) if graph.edges else 0))
        assert health["score"] == max(0, min(100, expected)), (graph.repo_name, health)
        assert health["cycleFiles"] == len(cyclic) and health["bridges"] == bridges


def test_template_reports_definitions_past_the_preview_instead_of_crashing(monkeypatch) -> None:
    # Regression: psf/requests crashed the workbench. A source preview stops at its line cap, and the
    # template read past the end when a moved definition lived further down the file. The cap is
    # patched to 400 here so this test keeps its original shape after Part 2 raised it to 5,000.
    monkeypatch.setattr(parser_module, "PREVIEW_MAX_LINES", 400)
    filler = "".join(f"# padding line {i}\n" for i in range(420))  # comments: no symbols, so the 80-symbol cap is not hit
    graph = _graph(
        {
            "pkg/__init__.py": "",
            "pkg/models.py": "from pkg.service import run\n" + filler + "\n\ndef make_user(name):\n    return name\n",
            "pkg/service.py": "from pkg.models import make_user\n" + filler + "\n\ndef run():\n    return make_user('ada')\n",
        }
    )
    models = next(n for n in graph.nodes if n.id == "pkg/models.py")
    assert models.source_preview_truncated  # the definition really is outside the preview
    template = _run(graph)["template"]
    assert template["ok"] is False and "past the analyzed part" in template["reason"], template


REQUESTS_LIKE = {
    # Shaped like psf/requests: __init__ <-> api, annotations that only resolve under TYPE_CHECKING.
    "pkg/__init__.py": '__version__ = "1.0"\n__title__ = "pkg"\n\nfrom .api import get, request\n',
    "pkg/api.py": (
        '"""API."""\n'
        "from __future__ import annotations\n"
        "\n"
        "from typing import TYPE_CHECKING\n"
        "\n"
        "from . import __title__, __version__, sessions\n"
        "from .models import (\n"
        "    Response,\n"
        ")\n"
        "\n"
        "if TYPE_CHECKING:\n"
        "    from typing import Any\n"
        "\n"
        "    from . import _types as _t\n"
        "\n"
        "\n"
        "def request(method: str, url: _t.Url, **kw: Any) -> Response:\n"
        "    return sessions.send(method, url)\n"
        "\n"
        "\n"
        "def get(url: _t.Url) -> Response:\n"
        '    return request("get", url)\n'
        "\n"
        "\n"
        "def banner() -> str:\n"
        "    return __title__ + __version__\n"
    ),
    "pkg/sessions.py": "from .models import Response\n\n\ndef send(method, url):\n    return Response(method + ' ' + url)\n",
    "pkg/models.py": "class Response:\n    def __init__(self, text):\n        self.text = text\n",
    "pkg/_types.py": "Url = str\n",
}


def test_template_copies_the_imports_the_moved_code_needs(tmp_path: Path) -> None:
    # Regression: on psf/requests the live template moved request()/get() without their imports,
    # so the new module failed with NameError on `_t`.
    graph = _graph(REQUESTS_LIKE)
    assert [c.nodes for c in graph.cycles] == [["pkg/__init__.py", "pkg/api.py"]]
    template = _run(graph)["template"]
    assert template["ok"], template
    assert template["newFile"] == "pkg/api_contracts.py" and sorted(template["moved"]) == ["get", "request"]

    after = _apply(tmp_path, REQUESTS_LIKE, template["patch"])
    contracts = after["pkg/api_contracts.py"]
    for needed in ("from __future__ import annotations", "from typing import TYPE_CHECKING", "if TYPE_CHECKING:",
                   "    from typing import Any", "    from . import _types as _t", "from .models import (", "    Response,"):
        assert needed in contracts.splitlines(), needed
    assert "__version__" not in contracts  # unused import back into the package is not copied (it would re-create the loop)
    assert contracts.index("from __future__") < contracts.index("from typing import TYPE_CHECKING")

    proc = subprocess.run(
        [sys.executable, "-c", "import pkg, pkg.api as a, pkg.api_contracts as c; "
         "assert pkg.get('u').text == 'get u'; assert a.get is c.get; assert a.banner() == 'pkg1.0'"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert _graph(after).cycles == []


HOOKS_LIKE = {
    # Shaped like psf/requests hooks.py <-> models.py: the moved function reads a module constant.
    "pkg/__init__.py": "",
    "pkg/hooks.py": (
        "from pkg.models import KINDS, Response\n\n"
        'HOOKS = ["response"]\n\n\n'
        "def default_hooks():\n    return {event: [] for event in HOOKS}\n\n\n"
        "def dispatch_hook(key, data: Response):\n    return data if key in HOOKS and key in KINDS else None\n"
    ),
    "pkg/models.py": (
        "from pkg.hooks import default_hooks\n\n"
        'KINDS = ["response"]\n\n\n'
        "class Response:\n    def __init__(self):\n        self.hooks = default_hooks()\n"
    ),
}


def test_template_moves_the_names_the_moved_code_depends_on(tmp_path: Path) -> None:
    # Regression: on psf/requests, default_hooks() was moved without HOOKS and raised NameError.
    template = _run(_graph(HOOKS_LIKE))["template"]
    assert template["ok"], template
    assert template["newFile"] == "pkg/hooks_contracts.py" and template["moved"] == ["HOOKS", "default_hooks"]
    assert any("plus HOOKS that it depends on" in n for n in template["notes"])
    after = _apply(tmp_path, HOOKS_LIKE, template["patch"])
    assert "Response" not in after["pkg/hooks_contracts.py"]  # unused import of the cycle partner is not copied
    proc = subprocess.run(
        [sys.executable, "-c", "from pkg.models import Response; from pkg.hooks import dispatch_hook, HOOKS; "
         "r = Response(); assert r.hooks == {'response': []}; assert dispatch_hook('response', r) is r; assert HOOKS == ['response']"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert _graph(after).cycles == []


def test_template_falls_back_to_a_cut_whose_definitions_fit(tmp_path: Path) -> None:
    filler = "".join(f"# padding line {i}\n" for i in range(420))
    files = {
        "pkg/__init__.py": "",
        "pkg/models.py": "from pkg.service import run\n" + filler + "\n\ndef make_user(name):\n    return name\n",
        "pkg/service.py": "from pkg.models import make_user\n\n\ndef run():\n    return 42\n",
    }
    template = _run(_graph(files))["template"]
    assert template["ok"], template
    assert template["moved"] == ["run"] and template["newFile"] == "pkg/service_contracts.py"
    assert _graph(_apply(tmp_path, files, template["patch"])).cycles == []
