"""Background parse jobs: one task per job, tracked so it cannot be garbage-collected mid-run.

Incremental: when the repo has an older snapshot, GitHub's compare API says which files changed,
those files are downloaded, and the unchanged files are reused from the stored sources.
"""

from __future__ import annotations

import asyncio
import logging
import os

from . import db
from .github_fetcher import (
    MAX_FILES_LIMIT,
    FetchError,
    changed_files,
    fetch_github_graph_with_sources,
)

log = logging.getLogger("legacylens.jobs")

MAX_FILES = MAX_FILES_LIMIT
MAX_DEPTH = 4
INCREMENTAL = os.getenv("LEGACYLENS_INCREMENTAL", "1").strip().lower() not in ("0", "false", "no", "off")

_tasks: set[asyncio.Task[None]] = set()


async def _incremental_inputs(
    repo_url: str, commit_sha: str
) -> tuple[str | None, dict[str, str] | None, set[str] | None]:
    """(baseline sha, reusable sources, changed paths) or (None, None, None) for a full analysis."""
    if not INCREMENTAL:
        return None, None, None
    try:
        latest = await db.latest_snapshot(repo_url)
    except Exception:
        log.exception("could not read the previous snapshot; running a full analysis")
        return None, None, None
    if latest is None:
        return None, None, None
    baseline_sha, _graph, sources = latest
    if baseline_sha == commit_sha or not sources:
        return None, None, None
    diff = await changed_files(repo_url, baseline_sha, commit_sha)
    if diff is None:
        return None, None, None
    changed, removed = diff
    reusable = {path: text for path, text in sources.items() if path not in removed}
    return baseline_sha, reusable, changed


async def _run(job_id: str, repo_url: str, commit_sha: str) -> None:
    await db.set_job_status(job_id, "parsing")
    try:
        baseline, reuse, changed = await _incremental_inputs(repo_url, commit_sha)
        if baseline is None:
            reuse, changed = None, None
        graph, sources = await fetch_github_graph_with_sources(
            repo_url, max_files=MAX_FILES, max_depth=MAX_DEPTH, commit_sha=commit_sha, reuse=reuse, changed=changed
        )
        if baseline is not None:
            graph.warnings.append(f"Incremental against {baseline[:12]}.")
        await db.save_snapshot(repo_url, commit_sha, graph, sources=sources)
    except FetchError as exc:
        await db.set_job_status(job_id, "failed", str(exc))
    except Exception as exc:  # never leave a job stuck in 'parsing'
        log.exception("job %s failed", job_id)
        await db.set_job_status(job_id, "failed", f"Analysis failed: {exc}")
    else:
        await db.set_job_status(job_id, "done")


def start(job_id: str, repo_url: str, commit_sha: str) -> None:
    task = asyncio.create_task(_run(job_id, repo_url, commit_sha))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
