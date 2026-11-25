#!/usr/bin/env python3
"""LegacyLens repo checks used by the Kiro hooks in .kiro/hooks/.

    python .kiro/hooks/scripts/legacylens_checks.py backend    # type hints (steering: tech.md) + pytest (live LLM test excluded)
    python .kiro/hooks/scripts/legacylens_checks.py frontend   # tsc --noEmit
    python .kiro/hooks/scripts/legacylens_checks.py report     # print failing checks recorded by the two above
    python .kiro/hooks/scripts/legacylens_checks.py prepush    # PreToolUse gate: blocks `git push` on leaked secrets / repo-rule violations
    python .kiro/hooks/scripts/legacylens_checks.py release    # full gate: repo rules + backend tests + frontend typecheck & build

Stdlib only. Results of `backend`/`frontend` runs are kept in the OS temp dir (never inside the repo)
so `report` can surface failures to the agent on the next prompt.
Exit codes: 0 ok, 1 check failed, 2 block (prepush/release with secrets or rule violations).
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
STATE = Path(tempfile.gettempdir()) / "legacylens-hooks" / "last-checks.json"
REPORT_MAX_AGE_SECONDS = 6 * 3600

SECRET_PATTERNS = {
    "Google API key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "OpenAI key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),
    "Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"),
    "GitHub token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{40,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "Private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
}
# Test fixtures use obviously fake keys such as "sk-test-fake-1234567890".
ALLOWLIST = re.compile(r"sk-test-fake|your[_-]?key|example|placeholder", re.I)
SKIP_SCAN_DIRS = {"node_modules", ".next", "__pycache__", ".pytest_cache", ".git", "dist", "build", ".venv", "venv"}
MAX_SCAN_BYTES = 1_000_000
# steering/tech.md: "Python (type hints everywhere)". Enforced on every backend check.
TYPED_DIRS = ("backend/app", "backend/tests", ".kiro/hooks/scripts")
SPEC_FILES = ("requirements.md", "design.md", "tasks.md")


def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        return 127, str(exc)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s: {' '.join(cmd)}"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def _tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.splitlines()[-lines:])


def _load_state() -> dict:
    try:
        data = json.loads(STATE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}  # missing or corrupt state file: start fresh
    return data if isinstance(data, dict) else {}


def _record(name: str, ok: bool, detail: str) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = _load_state()
    state[name] = {"ok": ok, "at": time.time(), "detail": _tail(detail, 30)}
    STATE.write_text(json.dumps(state, indent=2), "utf-8")


def _node() -> str | None:
    return os.environ.get("LEGACYLENS_NODE") or shutil.which("node")


# --------------------------------------------------------------------------- checks


def missing_type_hints() -> list[str]:
    """Functions in TYPED_DIRS without a return annotation or with an unannotated parameter."""
    problems: list[str] = []
    for base in TYPED_DIRS:
        for path in sorted((ROOT / base).rglob("*.py")):
            if any(part in SKIP_SCAN_DIRS for part in path.parts):
                continue
            try:
                tree = ast.parse(path.read_text("utf-8-sig"), filename=str(path))  # -sig: a BOM is valid Python
            except (OSError, SyntaxError) as exc:
                problems.append(f"{path.relative_to(ROOT).as_posix()}: cannot parse ({exc})")
                continue
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                params = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
                params += [a for a in (node.args.vararg, node.args.kwarg) if a is not None]
                untyped = [a.arg for a in params if a.annotation is None and a.arg not in ("self", "cls")]
                gaps = ([f"params {', '.join(untyped)}"] if untyped else []) + (["return"] if node.returns is None else [])
                if gaps:
                    rel = path.relative_to(ROOT).as_posix()
                    problems.append(f"{rel}:{node.lineno}: {node.name}() missing type hints ({'; '.join(gaps)})")
    return problems


def check_backend(record: bool = True) -> bool:
    hints = missing_type_hints()
    if hints:
        print("[backend] type hints FAILED (steering/tech.md: type hints everywhere)\n- " + "\n- ".join(hints[:30]))
    code, out = _run([sys.executable, "-m", "pytest", "-q", "-k", "not live", "-p", "no:cacheprovider"], BACKEND, 300)
    ok = code == 0 and not hints
    print(f"[backend] pytest {'passed' if code == 0 else 'FAILED'}\n{_tail(out, 8 if code == 0 else 30)}")
    if record:
        detail = ("Missing type hints:\n- " + "\n- ".join(hints[:30]) + "\n\n" if hints else "") + out
        _record("backend", ok, detail)
    return ok


def check_frontend(record: bool = True, build: bool = False) -> bool:
    node = _node()
    tsc = FRONTEND / "node_modules" / "typescript" / "bin" / "tsc"
    if not node or not tsc.exists():
        msg = "skipped: Node.js not on PATH (set LEGACYLENS_NODE) or frontend dependencies not installed (npm install)."
        print(f"[frontend] {msg}")
        if record:
            _record("frontend", True, msg)
        return True
    code, out = _run([node, str(tsc), "--noEmit"], FRONTEND, 300)
    ok = code == 0
    print(f"[frontend] tsc --noEmit {'passed' if ok else 'FAILED'}" + ("" if ok else f"\n{_tail(out)}"))
    if ok and build:
        code, out = _run([node, str(FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"), "build"], FRONTEND, 600)
        ok = code == 0
        print(f"[frontend] next build {'passed' if ok else 'FAILED'}\n{_tail(out, 12 if ok else 30)}")
    if record:
        _record("frontend", ok, out)
    return ok


def _repo_files() -> list[Path]:
    code, out = _run(["git", "ls-files", "-co", "--exclude-standard"], ROOT, 60)
    if code == 0:
        return [ROOT / line for line in out.splitlines() if line.strip()]
    files = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_SCAN_DIRS]
        files.extend(Path(dirpath) / f for f in filenames)
    return files


def scan_repo_rules() -> list[str]:
    """Secrets in files that would be committed, tracked .env files, and the `.kiro/ must stay committed` rule."""
    problems: list[str] = []
    for path in _repo_files():
        rel = path.relative_to(ROOT).as_posix()
        if any(part in SKIP_SCAN_DIRS for part in path.parts):
            continue
        name = path.name
        if (name == ".env" or (name.startswith(".env.") and name != ".env.example")) and path.exists():
            problems.append(f"{rel}: environment file would be committed (must stay git-ignored)")
        try:
            if not path.is_file() or path.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = path.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        for label, pattern in SECRET_PATTERNS.items():
            for match in pattern.finditer(text):
                if ALLOWLIST.search(match.group(0)):  # judge the matched token only, never the whole line
                    continue
                line_no = text.count("\n", 0, match.start()) + 1
                problems.append(f"{rel}:{line_no}: possible {label} ({match.group(0)[:6]}…)")
    code, out = _run(["git", "check-ignore", "-q", ".kiro/steering/product.md"], ROOT, 30)
    if code == 0:
        problems.append(".kiro/ is git-ignored; it is part of the deliverable and must stay committed")
    # Hackathon rule: no .kiro sub-folder may be git-ignored either (generated __pycache__ aside).
    code, out = _run(["git", "ls-files", "-o", "-i", "--exclude-standard", "--", ".kiro"], ROOT, 30)
    if code == 0:
        problems.extend(
            f"{line}: file under .kiro/ is git-ignored (the whole .kiro/ tree must be committed)"
            for line in out.splitlines()
            if line.strip() and "__pycache__" not in line
        )
    for required in (".kiro/steering/product.md", ".kiro/specs/legacylens-mvp/tasks.md", "LICENSE"):
        if not (ROOT / required).exists():
            problems.append(f"missing required file: {required}")
    # steering/structure.md: every feature spec folder carries the full requirements -> design -> tasks set.
    specs = ROOT / ".kiro" / "specs"
    for spec in sorted(p for p in specs.iterdir() if p.is_dir()) if specs.exists() else []:
        for name in SPEC_FILES:
            if not (spec / name).exists():
                problems.append(f".kiro/specs/{spec.name}/{name}: missing (each spec needs {', '.join(SPEC_FILES)})")
    # App source that must never be git-ignored (a stray template rule once hid frontend/lib/).
    sources = [
        p.relative_to(ROOT).as_posix()
        for base in (BACKEND / "app", FRONTEND / "app", FRONTEND / "components", FRONTEND / "lib")
        if base.exists()
        for p in base.rglob("*")
        if p.is_file() and not any(part in SKIP_SCAN_DIRS for part in p.parts)
    ]
    sources += [".kiro/hooks/scripts/legacylens_checks.py", "frontend/.env.example"]
    if sources:
        code, out = _run(["git", "check-ignore", "--", *sources], ROOT, 60)
        if code == 0:
            problems.extend(f"{path}: app source is git-ignored and would never be committed" for path in out.splitlines() if path)
    return problems


# --------------------------------------------------------------------------- commands


def cmd_report() -> int:
    state = _load_state()
    failing = {k: v for k, v in state.items() if not v.get("ok") and time.time() - v.get("at", 0) < REPORT_MAX_AGE_SECONDS}
    if failing:
        print("LegacyLens post-edit checks are failing. Fix these before continuing:")
        for name, info in failing.items():
            print(f"\n--- {name} ---\n{info.get('detail', '')}")
    return 0


def _stdin_mentions_git_push() -> bool:
    if sys.stdin is None or sys.stdin.isatty():
        return False
    raw = sys.stdin.read()
    return bool(re.search(r"\bgit\b[^\n\"']{0,40}\bpush\b", raw))


def cmd_prepush() -> int:
    if not _stdin_mentions_git_push():
        return 0
    problems = scan_repo_rules()
    if problems:
        print("Blocked `git push`: LegacyLens release gate found problems:\n- " + "\n- ".join(problems), file=sys.stderr)
        return 2
    print("LegacyLens release gate: no secrets or repo-rule violations found.")
    return 0


def cmd_release() -> int:
    problems = scan_repo_rules()
    print("[repo] " + ("no secrets or rule violations" if not problems else "PROBLEMS:\n- " + "\n- ".join(problems)))
    backend_ok = check_backend(record=False)
    frontend_ok = check_frontend(record=False, build=True)
    if problems:
        return 2
    return 0 if backend_ok and frontend_ok else 1


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252; tool output contains ✓ etc.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    command = argv[1] if len(argv) > 1 else "release"
    if command == "backend":
        return 0 if check_backend() else 1
    if command == "frontend":
        return 0 if check_frontend() else 1
    if command == "report":
        return cmd_report()
    if command == "prepush":
        return cmd_prepush()
    if command == "release":
        return cmd_release()
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True  # keep generated files out of .kiro/
    sys.exit(main(sys.argv))
