"""V4: prove a Cycle Breaker patch breaks the cycle before the user trusts it.

The patch is applied in a temporary directory, the patched files are re-parsed, and Tarjan's cycle
search runs again on the rebuilt graph.

Honest limits:

* **Static verification only.** It proves the parsed import cycle is gone. It does not run the code, so
  a runtime error that the parsers do not see is not caught.
* **Only the posted files are re-parsed.** A patch that breaks a file outside `sources` is not seen here.
* **`git apply` must be available.** Without it the answer is `verified: false` with a clear message,
  never an exception.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from .graph_engine import find_cycles
from .models import PatchVerification
from .parser import analyze_file, build_graph

MAX_SOURCES = 500
MAX_TOTAL_CHARS = 5_000_000
PATCH_TIMEOUT_SECONDS = 30
_GIT = shutil.which("git")


def _safe_relative(path: str) -> Optional[Path]:
    """A workspace-relative path, or None for absolute paths, drive letters and `..` escapes."""
    clean = path.replace("\\", "/").strip()
    if not clean or clean.startswith("/") or ":" in clean.split("/")[0]:
        return None
    parts = [part for part in clean.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return Path(*parts)


def _failure(message: str, remaining: Optional[list[str]] = None) -> PatchVerification:
    return PatchVerification(verified=False, message=message, remaining_cycle=remaining or [])


def _cycle_members(nodes, edges, files: set[str]) -> list[list[str]]:
    file_nodes, file_edges = (
        [n for n in nodes if n.node_type == "file" and n.id in files],
        [e for e in edges if e.source in files and e.target in files],
    )
    return [list(c.nodes) for c in find_cycles(file_nodes, file_edges)]


def verify_patch(sources: dict[str, str], patch: str, cycle_nodes: list[str]) -> PatchVerification:
    """Apply `patch` to `sources` in a temp dir, re-parse, and report whether the cycle is gone."""
    if not patch.strip():
        return _failure("The patch is empty, so nothing was verified.")
    if not sources:
        return _failure("No file contents were posted, so the patch cannot be checked.")
    if len(sources) > MAX_SOURCES or sum(len(text) for text in sources.values()) > MAX_TOTAL_CHARS:
        return _failure("The posted files are too large to verify.")

    before_nodes, before_edges, _ = build_graph(sources)
    before_ids = {n.id for n in before_nodes if n.node_type == "file"}
    cycle_set = set(cycle_nodes) or {
        node_id for cycle in _cycle_members(before_nodes, before_edges, before_ids) for node_id in cycle
    }

    try:
        with tempfile.TemporaryDirectory(prefix="legacylens-verify-") as temp_dir:
            root = Path(temp_dir)
            written: set[str] = set()
            for path, text in sources.items():
                relative = _safe_relative(path)
                if relative is None:
                    return _failure(f"Refused an unsafe path in the posted files: {path!r}.")
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
                written.add(relative.as_posix())

            if _GIT is None:
                return _failure("git is not installed, so the patch could not be applied.")
            patch_file = root / ".legacylens.patch"
            patch_file.write_text(patch, encoding="utf-8")
            try:
                applied = subprocess.run(
                    [_GIT, "apply", "-p1", "--whitespace=nowarn", ".legacylens.patch"],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=PATCH_TIMEOUT_SECONDS,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return _failure(f"The patch could not be applied: {exc}")
            if applied.returncode != 0:
                detail = (applied.stderr or applied.stdout).strip().splitlines()
                return _failure(f"git apply rejected the patch: {detail[0] if detail else 'unknown error'}")
            patch_file.unlink(missing_ok=True)

            after: dict[str, str] = {}
            for file in sorted(root.rglob("*")):
                if not file.is_file() or ".legacylens.patch" in file.name:
                    continue
                relative = file.relative_to(root).as_posix()
                try:
                    after[relative] = file.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    return _failure(f"Could not read {relative} after the patch: {exc}")

            removed = sorted(set(after) - set(sources))
            changed = sorted(path for path in after if path in sources and after[path] != sources[path])
            added = sorted(set(after) - set(sources))

            # A file that another cycle member still imports, but the patch removed: broken reference.
            broken = [
                (edge.source, edge.target)
                for edge in before_edges
                if edge.target in cycle_set
                and edge.target not in after
                and edge.source in after
                and edge.target != edge.source
            ]
            if broken:
                source, target = broken[0]
                return PatchVerification(
                    verified=False,
                    message=(
                        f"`{source}` still imports `{target}`, which the patch removed or renamed. "
                        "Update that import before using this patch."
                    ),
                    remaining_cycle=[source, target],
                    applied_files=changed,
                    new_files=added,
                )

            reparsed: dict[str, str] = {}
            for path in sorted(set(changed) | set(added)):
                try:
                    facts = analyze_file(path, after[path])
                except Exception as exc:  # a parser problem must not crash the request
                    return PatchVerification(
                        verified=False,
                        message=f"Re-parsing `{path}` failed, so the patch is unverified: {exc}",
                        applied_files=changed,
                        new_files=added,
                    )
                if facts.parse_error:
                    return PatchVerification(
                        verified=False,
                        message=f"`{path}` no longer parses after the patch: {facts.parse_error}",
                        remaining_cycle=sorted(cycle_set),
                        applied_files=changed,
                        new_files=added,
                    )
                reparsed[path] = facts.language or "python"

            nodes, edges, _ = build_graph(after)
            files = {n.id for n in nodes if n.node_type == "file"}
            remaining = [
                cycle
                for cycle in _cycle_members(nodes, edges, files)
                if cycle_set & set(cycle)
            ]
            if remaining:
                return PatchVerification(
                    verified=False,
                    message=(
                        "The patch was applied, but a cycle still includes these files. "
                        "A hidden dependency may still exist."
                    ),
                    remaining_cycle=sorted(remaining[0]),
                    applied_files=changed,
                    new_files=added,
                )

            return PatchVerification(
                verified=True,
                message=(
                    f"Cycle broken: {len(changed)} file(s) changed, {len(added)} file(s) added, "
                    f"{len(removed)} removed. Re-parsed and re-checked with no cycle among the original files."
                ),
                applied_files=changed,
                new_files=added,
            )
    except Exception as exc:  # last resort: never crash the endpoint
        return _failure(f"Verification could not finish: {exc}")
