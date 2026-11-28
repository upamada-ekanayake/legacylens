#!/usr/bin/env python3
"""Write docs/CODEBASE.md: the repo tree, the screenshots, and the full contents of every tracked file.

    python .kiro/hooks/scripts/codebase_doc.py

Only files tracked by git are read (`git ls-files`), so git-ignored files such as backend/.env,
frontend/.env.local, node_modules/ and .next/ can never end up in the document. Binary files are
listed with their size; screenshots are also shown as images. Stdlib only.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT_REL = "docs/CODEBASE.md"
SCREENSHOTS_REL = "docs/images/screenshots"

LANG = {
    ".py": "python", ".ts": "typescript", ".tsx": "tsx", ".js": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".json": "json", ".md": "markdown", ".css": "css", ".yml": "yaml",
    ".yaml": "yaml", ".toml": "toml", ".txt": "text", ".svg": "xml", ".html": "html",
}
NAMED = {"Procfile": "text", "LICENSE": "text", ".gitignore": "gitignore", ".env.example": "bash"}
SCREENSHOT_CAPTIONS = {
    "01-blast-radius.png": "Blast radius of `backend/auth.py`, with the Health 81 HEURISTIC badge and Top hotspot chip",
    "02-midnight-bridges.png": "Midnight Lab theme with the cross-language HTTP edge card pinned",
    "03-what-if-simulator.png": "What-if simulator: changing the signature of `require_session`",
    "04-archaeologist-ai.png": "Archaeologist AI answer with citations checked against the graph",
    "05-requests-quick-finder.png": "psf/requests analyzed live, quick finder searching for `Session`",
    "06-requests-cycle-breaker.png": "Cycle Breaker on psf/requests: the 8-file loop and the 9 imports to decouple",
    "07-requests-refactor-diff.png": "Generate Refactor Diff on psf/requests: labeled template patch and Copy Patch",
    "08-export-menu.png": "Export menu: Markdown report, Mermaid diagram, SARIF and JSON",
    "09-mobile.png": "Phone (390 px): the graph fits at first paint",
    "10-mobile-drawer.png": "Phone: inspector and AI drawer",
    "11-mobile-selected.png": "Phone with a file selected: trace bar, health badge and hotspot stay on screen",
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True, encoding="utf-8").stdout


def tree(paths: list[str]) -> str:
    nested: dict[str, dict] = {}
    for p in paths:
        node = nested
        for part in p.split("/"):
            node = node.setdefault(part, {})
    lines = [f"{ROOT.name}/"]

    def walk(node: dict[str, dict], prefix: str) -> None:
        items = sorted(node.items(), key=lambda kv: (not kv[1], kv[0].lower()))  # folders first
        for i, (name, child) in enumerate(items):
            last = i == len(items) - 1
            lines.append(f"{prefix}{'└── ' if last else '├── '}{name}{'/' if child else ''}")
            if child:
                walk(child, prefix + ("    " if last else "│   "))

    walk(nested, "")
    return "\n".join(lines)


def anchor(path: str) -> str:
    """GitHub's heading anchor for "### `path`": lower case, punctuation dropped, spaces to dashes."""
    return re.sub(r"[^a-z0-9 _-]", "", path.lower()).replace(" ", "-")


def read_text(data: bytes) -> str | None:
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def build() -> tuple[str, dict[str, int]]:
    tracked = sorted(p for p in git("ls-files").splitlines() if p and p != OUT_REL)
    index: list[str] = []
    sections: list[str] = []
    stats = {"files": len(tracked), "text": 0, "binary": 0, "lines": 0}
    for rel in tracked:
        data = (ROOT / rel).read_bytes()
        body = read_text(data)
        if body is not None:
            body = body.replace("\r\n", "\n")  # Windows checkouts: one line-ending style in the document
        if body is None:
            stats["binary"] += 1
            index.append(f"- [`{rel}`](#{anchor(rel)}) (binary, {len(data):,} bytes)")
            shown = f"\n\n![{rel}]({Path(rel).relative_to('docs').as_posix()})" if rel.startswith(SCREENSHOTS_REL) else ""
            sections.append(f"### `{rel}`\n\nBinary file ({len(data):,} bytes); not shown as text.{shown}\n")
            continue
        lines = body.count("\n") + (0 if body.endswith("\n") or not body else 1)
        stats["text"] += 1
        stats["lines"] += lines
        lang = NAMED.get(Path(rel).name) or LANG.get(Path(rel).suffix.lower(), "text")
        fence = "`" * max(3, max((len(m) for m in re.findall(r"`+", body)), default=0) + 1)
        index.append(f"- [`{rel}`](#{anchor(rel)}) ({lines:,} lines)")
        sections.append(f"### `{rel}`\n\n{lines:,} lines\n\n{fence}{lang}\n{body.rstrip(chr(10))}\n{fence}\n")

    shots = sorted(p for p in tracked if p.startswith(SCREENSHOTS_REL + "/") and p.endswith(".png"))
    gallery = "\n".join(
        f"**{SCREENSHOT_CAPTIONS.get(Path(p).name, Path(p).stem)}** (`{p}`)\n\n![{Path(p).stem}]({Path(p).relative_to('docs').as_posix()})\n"
        for p in shots
    ) or "No screenshots are tracked yet."
    commit = git("log", "-1", "--format=%h %ad %s", "--date=short").strip()
    head = f"""# LegacyLens codebase

Every file tracked in git, with its full contents: {stats['files']} files ({stats['text']} text, {stats['binary']} binary), {stats['lines']:,} lines of text.

- Generated by `python .kiro/hooks/scripts/codebase_doc.py` from commit `{commit}`; re-run it after changing files.
- Built from `git ls-files`, so git-ignored files (`backend/.env`, `frontend/.env.local`, `node_modules/`, `.next/`, `review_screenshots/`) are never included.
- This file lists itself in the tree but does not include its own contents.
- Live app: https://legacylens-eight.vercel.app · Backend: https://legacylens-blqx.onrender.com/health

## Contents

1. [Structure](#structure)
2. [Screenshots](#screenshots)
3. [File index](#file-index)
4. [Files](#files)

## Structure

```text
{tree(tracked + [OUT_REL])}
```

## Screenshots

Taken from the live site with the Render backend.

{gallery}
## File index

{chr(10).join(index)}

## Files

"""
    return head + "\n".join(sections), stats


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    text, stats = build()
    out = ROOT / OUT_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT_REL}: {stats['files']} files ({stats['text']} text, {stats['binary']} binary), "
          f"{stats['lines']:,} lines, {out.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
