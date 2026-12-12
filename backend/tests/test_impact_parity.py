"""The frontend's optimistic blast radius (frontend/lib/graphAlgo.ts) must equal the engine's.

Runs the real TypeScript through Node's built-in type stripping. Skips when Node >= 22.18 is not
available (set LEGACYLENS_NODE to a node binary to run it without Node on PATH).
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.graph_engine import compute_blast_radius
from app.models import GraphPayload
from app.parser import build_graph
from app.sample_data import get_sample_graph

SCRIPT = Path(__file__).resolve().parents[2] / "frontend" / "scripts" / "impact-parity.mjs"


def _node() -> str | None:
    node = os.getenv("LEGACYLENS_NODE") or shutil.which("node")
    if not node or not SCRIPT.exists():
        return None
    try:
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.(\d+)", version.strip())
    if not m or (int(m.group(1)), int(m.group(2))) < (22, 18):
        return None
    return node


def _graphs() -> dict[str, GraphPayload]:
    cyclic_nodes, cyclic_edges, cyclic_cycles = build_graph(
        {
            "pkg/a.py": "from pkg.b import load\n",
            "pkg/b.py": "from pkg.c import Config, parse\n",
            "pkg/c.py": "import pkg.a\nclass Config: ...\ndef parse(): ...\n",
            "pkg/d.py": "from pkg.a import x\n",
            "web/App.tsx": "import { z } from './util';\nfetch('/api/items');\n",
            "web/util.ts": "export const z = 1;\n",
            "server/api.py": "from flask import Flask\napp = Flask(__name__)\n@app.route('/api/items')\ndef items(): ...\n",
        }
    )
    return {
        "sample": get_sample_graph(),
        "cyclic+polyglot": GraphPayload(
            source_type="github", repo_name="t/cyc", nodes=cyclic_nodes, edges=cyclic_edges, cycles=cyclic_cycles
        ),
    }


@pytest.mark.parametrize("name", ["sample", "cyclic+polyglot"])
def test_browser_blast_radius_matches_engine(name: str) -> None:
    node = _node()
    if node is None:
        pytest.skip("Node >= 22.18 not available (set LEGACYLENS_NODE)")
    graph = _graphs()[name]
    proc = subprocess.run(
        [node, str(SCRIPT)],
        input=graph.model_dump_json(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    browser = json.loads(proc.stdout)
    files = [n for n in graph.nodes if n.node_type == "file"]
    assert len(browser) == len(files)
    for n in files:
        engine = compute_blast_radius(n.id, graph.nodes, graph.edges).model_dump()
        assert browser[n.id] == engine, f"{name}:{n.id}"
