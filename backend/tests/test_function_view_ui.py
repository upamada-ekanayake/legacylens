"""The function detail view utilities must return the right subgraph (frontend Part 5).

Runs the real TypeScript through Node's built-in type stripping. Skips when Node >= 22.18 is not
available (set LEGACYLENS_NODE to a node binary to run it without Node on PATH).
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "frontend"
SCRIPTS = [
    ROOT / "scripts" / "function-subgraph.test.mjs",
    ROOT / "scripts" / "virtual-lines.test.mjs",
]


def _node() -> str | None:
    node = os.getenv("LEGACYLENS_NODE") or shutil.which("node")
    if not node or not all(script.exists() for script in SCRIPTS):
        return None
    try:
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.(\d+)", version.strip())
    if not m or (int(m.group(1)), int(m.group(2))) < (22, 18):
        return None
    return node


@pytest.mark.parametrize("script", SCRIPTS, ids=[s.name for s in SCRIPTS])
def test_frontend_unit_script(script: Path) -> None:
    node = _node()
    if node is None:
        pytest.skip("Node >= 22.18 not available (set LEGACYLENS_NODE)")
    proc = subprocess.run(
        [node, "--test", str(script)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "fail 0" in proc.stdout, proc.stdout
