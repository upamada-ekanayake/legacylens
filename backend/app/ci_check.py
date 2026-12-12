"""V5 CI guardrail: fail a pull request that makes the architecture worse.

    python -m app.ci_check --repo-path . --base-sha origin/main --head-sha HEAD

Two independent facts are compared against the base revision:

* cycles introduced (head has more circular dependencies than base),
* high-risk files without tests increased (blast-radius score >= 60 and not a test file).

Exit code 1 when either check regresses, 0 otherwise. Static analysis only: nothing is executed.

Honest limits: the base graph is read with `git show`, so the base commit must be in the local clone.
Only `.py`/JS/TS/Go/Java/C#/PHP files below `--repo-path` are read, up to `--max-files`.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Optional

from .graph_engine import compute_blast_radius
from .models import GraphPayload
from .parser import build_graph, is_supported

HIGH_RISK_SCORE = 60
DEFAULT_MAX_FILES = 500
_SKIP_DIRS = {".git", "node_modules", ".next", "dist", "build", "venv", ".venv", "__pycache__", ".mypy_cache"}


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip() or f"git {' '.join(args)} failed")
    return result.stdout


def head_files(root: Path, max_files: int = DEFAULT_MAX_FILES) -> dict[str, str]:
    """Source text of every supported file in the working tree."""
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if len(files) >= max_files:
            break
        if not path.is_file() or not is_supported(path.name):
            continue
        relative = path.relative_to(root).as_posix()
        if any(part in _SKIP_DIRS for part in path.relative_to(root).parts[:-1]):
            continue
        try:
            files[relative] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return files


def base_files(root: Path, ref: str, max_files: int = DEFAULT_MAX_FILES) -> dict[str, str]:
    """Source text of the supported files at `ref`, read with `git show` (no checkout)."""
    listed = _git(root, "ls-tree", "-r", "--name-only", ref).splitlines()
    files: dict[str, str] = {}
    for name in sorted(listed):
        if len(files) >= max_files:
            break
        if not is_supported(name) or any(part in _SKIP_DIRS for part in name.split("/")[:-1]):
            continue
        try:
            files[name] = _git(root, "show", f"{ref}:{name}")
        except RuntimeError:
            continue
    return files


def changed_paths(root: Path, base: str, head: str, max_files: int = DEFAULT_MAX_FILES) -> list[str]:
    """Supported files that differ between base and head: only these are parsed, to keep CI fast."""
    text = _git(root, "diff", "--name-only", "--diff-filter=ACMR", base, head)
    paths = [name for name in text.splitlines() if name and is_supported(name)]
    return paths[:max_files]


def read_head(root: Path, names: list[str]) -> dict[str, str]:
    files: dict[str, str] = {}
    for name in names:
        try:
            files[name] = (root / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return files


def read_base(root: Path, ref: str, names: list[str]) -> dict[str, str]:
    files: dict[str, str] = {}
    for name in names:
        try:
            files[name] = _git(root, "show", f"{ref}:{name}")
        except RuntimeError:
            continue
    return files


def high_risk_without_tests(graph: GraphPayload) -> list[str]:
    risky: list[str] = []
    for node in graph.nodes:
        if node.node_type != "file" or node.is_test:
            continue
        if compute_blast_radius(node.id, graph.nodes, graph.edges).risk_score >= HIGH_RISK_SCORE:
            risky.append(node.id)
    return sorted(risky)


def evaluate(base: GraphPayload, head: GraphPayload) -> tuple[bool, list[str]]:
    """(pass, output lines). `pass` is False when a guardrail regressed."""
    lines: list[str] = []
    new_cycles = len(head.cycles) - len(base.cycles)
    before_risky = high_risk_without_tests(base)
    after_risky = high_risk_without_tests(head)
    gained = sorted(set(after_risky) - set(before_risky))
    failed = new_cycles > 0 or bool(gained)

    lines.append(f"Files: base {len(base.nodes)} / head {len(head.nodes)}")
    lines.append(f"Cycles: base {len(base.cycles)} / head {len(head.cycles)}")
    if new_cycles > 0:
        lines.append(f"FAIL: {new_cycles} cycle(s) introduced")
        for cycle in head.cycles:
            lines.append(f"  - {cycle.description}")
    if gained:
        lines.append(f"FAIL: {len(gained)} high-risk file(s) without tests added")
        for path in gained[:10]:
            lines.append(f"  - {path}")
    lines.append(f"High-risk files without tests: base {len(before_risky)} / head {len(after_risky)}")
    lines.append("PASS" if not failed else "FAILED: architectural debt increased")
    return not failed, lines


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fail a pull request that adds cycles or risky untested files.")
    parser.add_argument("--repo-path", default=".", help="checkout of the repository (default: .)")
    parser.add_argument("--base-sha", required=True, help="base revision, e.g. the PR base SHA")
    parser.add_argument("--head-sha", default="HEAD", help="head revision (only printed; files come from --repo-path)")
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    args = parser.parse_args(argv)

    root = Path(args.repo_path).resolve()
    if not root.is_dir():
        print(f"FAIL: {root} is not a directory")
        return 1
    try:
        paths = changed_paths(root, args.base_sha, args.head_sha, args.max_files)
    except RuntimeError as exc:
        print(f"FAIL: could not compare {args.base_sha} and {args.head_sha}: {exc}")
        return 1
    base_sources = read_base(root, args.base_sha, paths)
    head_sources = read_head(root, paths)
    print(f"Changed supported files: {len(paths)} (new files: {len(set(head_sources) - set(base_sources))})")
    if not head_sources:
        print("PASS: no supported source files changed")
        return 0

    base_nodes, base_edges, base_cycles = build_graph(base_sources)
    head_nodes, head_edges, head_cycles = build_graph(head_sources)
    base = GraphPayload(source_type="github", repo_name=str(root), nodes=base_nodes, edges=base_edges, cycles=base_cycles)
    head = GraphPayload(
        source_type="github", repo_name=f"{root}@{args.head_sha}", nodes=head_nodes, edges=head_edges, cycles=head_cycles
    )

    passed, lines = evaluate(base, head)
    print("\n".join(lines))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
