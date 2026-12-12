"""Postgres storage for V2: repos, commits, snapshots and parse jobs (asyncpg, no ORM).

The database is optional. With no `DATABASE_URL` the app runs exactly as V1 does (stateless and in
memory), so a local demo or the test suite needs no Postgres. Set `DATABASE_URL` to turn on saved
snapshots and background jobs.

`graph_json` is the main read path: one row rebuilds the whole graph for the frontend. It is JSONB, so
SQL can still query inside it later.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from typing import Optional

import asyncpg

from .models import GraphPayload

log = logging.getLogger("legacylens.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    id UUID PRIMARY KEY,
    url TEXT UNIQUE NOT NULL,
    default_branch TEXT
);

CREATE TABLE IF NOT EXISTS commits (
    sha TEXT PRIMARY KEY,
    repo_id UUID REFERENCES repos(id),
    message TEXT,
    analyzed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS snapshots (
    commit_sha TEXT PRIMARY KEY REFERENCES commits(sha),
    graph_json JSONB NOT NULL,
    -- V2: source text of the analyzed files, so the next commit can reuse unchanged files
    -- without downloading them again. NULL for snapshots written before this column existed.
    sources_json JSONB,
    -- V5: a named, shareable report. Link-based only: `is_public` means anyone with the name can read it.
    report_name TEXT,
    is_public BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ
);

ALTER TABLE snapshots ADD COLUMN IF NOT EXISTS sources_json JSONB;
ALTER TABLE snapshots ADD COLUMN IF NOT EXISTS report_name TEXT;
ALTER TABLE snapshots ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS snapshots_report_name ON snapshots (report_name) WHERE report_name IS NOT NULL;

CREATE TABLE IF NOT EXISTS jobs (
    id UUID PRIMARY KEY,
    repo_url TEXT NOT NULL,
    commit_sha TEXT,
    status TEXT NOT NULL,
    error_message TEXT,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
);
"""

_pool: Optional[asyncpg.Pool] = None
_init_lock: Optional[asyncio.Lock] = None


def dsn() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    # Render/Heroku hand out postgres://, which asyncpg does not read as a DSN scheme.
    return url.replace("postgres://", "postgresql://", 1) if url.startswith("postgres://") else url


def available() -> bool:
    return _pool is not None


async def init() -> bool:
    """Create the pool and the tables once. Returns False (and stays off) when no database is configured."""
    global _pool, _init_lock
    if not dsn():
        return False
    if _pool is not None:
        return True
    if _init_lock is None:
        _init_lock = asyncio.Lock()
    async with _init_lock:
        if _pool is not None:
            return True
        try:
            pool = await asyncio.wait_for(asyncpg.create_pool(dsn(), min_size=1, max_size=5, timeout=8), timeout=10)
            async with pool.acquire() as conn:
                await conn.execute(SCHEMA)
        except Exception as exc:  # bad DSN, database down: keep serving, just without persistence
            log.warning("database unavailable, running without persistence: %s", exc)
            return False
        _pool = pool
        return True


async def close() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def _decode_graph(value: object) -> Optional[GraphPayload]:
    if value is None:
        return None
    try:
        data = json.loads(value) if isinstance(value, (str, bytes)) else value
        return GraphPayload.model_validate(data)
    except Exception as exc:  # a corrupt row must not take the API down
        log.warning("stored graph could not be read: %s", exc)
        return None


async def save_report(commit_sha: str, report_name: str, is_public: bool) -> bool:
    """Name an existing snapshot. False when no snapshot row matches the commit."""
    if _pool is None:
        return False
    async with _pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE snapshots SET report_name = $1, is_public = $2 WHERE commit_sha = $3",
            report_name,
            is_public,
            commit_sha,
        )
    return result.endswith(" 1")


async def load_report(report_name: str) -> Optional[GraphPayload]:
    """A saved report by name. Only public reports are returned: links are the only access control."""
    if _pool is None:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT graph_json FROM snapshots WHERE report_name = $1 AND is_public", report_name
        )
    return _decode_graph(row["graph_json"]) if row else None


async def load_snapshot(commit_sha: str) -> Optional[GraphPayload]:
    if _pool is None:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT graph_json FROM snapshots WHERE commit_sha = $1", commit_sha)
    return _decode_graph(row["graph_json"]) if row else None


async def save_snapshot(
    repo_url: str,
    commit_sha: str,
    graph: GraphPayload,
    message: Optional[str] = None,
    sources: Optional[dict[str, str]] = None,
) -> None:
    """Store the graph for one commit, plus the repo/commit rows it belongs to."""
    if _pool is None:
        return
    graph_json = json.dumps(graph.model_dump(mode="json"))
    sources_json = json.dumps(sources) if sources else None
    async with _pool.acquire() as conn, conn.transaction():
        repo_id = await conn.fetchval(
            """
            INSERT INTO repos (id, url, default_branch)
            VALUES ($1, $2, $3)
            ON CONFLICT (url) DO UPDATE SET default_branch = COALESCE(EXCLUDED.default_branch, repos.default_branch)
            RETURNING id
            """,
            uuid.uuid4(),
            repo_url,
            None,
        )
        await conn.execute(
            """
            INSERT INTO commits (sha, repo_id, message, analyzed_at)
            VALUES ($1, $2, $3, now())
            ON CONFLICT (sha) DO UPDATE SET analyzed_at = now()
            """,
            commit_sha,
            repo_id,
            message,
        )
        await conn.execute(
            """
            INSERT INTO snapshots (commit_sha, graph_json, sources_json, created_at)
            VALUES ($1, $2::jsonb, $3::jsonb, now())
            ON CONFLICT (commit_sha) DO UPDATE
                SET graph_json = EXCLUDED.graph_json,
                    sources_json = COALESCE(EXCLUDED.sources_json, snapshots.sources_json)
            """,
            commit_sha,
            graph_json,
            sources_json,
        )


async def load_sources(commit_sha: str) -> Optional[dict[str, str]]:
    """Source text saved with a snapshot, or None when the row is old or the decode fails."""
    if _pool is None:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT sources_json FROM snapshots WHERE commit_sha = $1", commit_sha)
    if not row or row["sources_json"] is None:
        return None
    try:
        data = json.loads(row["sources_json"]) if isinstance(row["sources_json"], (str, bytes)) else row["sources_json"]
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else None
    except Exception as exc:
        log.warning("stored sources could not be read: %s", exc)
        return None


async def latest_snapshot(repo_url: str) -> Optional[tuple[str, GraphPayload, Optional[dict[str, str]]]]:
    """(commit_sha, graph, sources) of the newest snapshot for this repo URL, else None."""
    if _pool is None:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT s.commit_sha, s.graph_json, s.sources_json
            FROM snapshots s
            JOIN commits c ON c.sha = s.commit_sha
            JOIN repos r ON r.id = c.repo_id
            WHERE r.url = $1
            ORDER BY s.created_at DESC, s.commit_sha DESC
            LIMIT 1
            """,
            repo_url,
        )
    if not row:
        return None
    graph = _decode_graph(row["graph_json"])
    if graph is None:
        return None
    return row["commit_sha"], graph, await load_sources(row["commit_sha"])


async def create_job(repo_url: str, commit_sha: Optional[str]) -> str:
    if _pool is None:
        raise RuntimeError("database is not configured")
    job_id = str(uuid.uuid4())
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO jobs (id, repo_url, commit_sha, status, created_at, updated_at)
            VALUES ($1, $2, $3, 'pending', now(), now())
            """,
            job_id,
            repo_url,
            commit_sha,
        )
    return job_id


async def set_job_status(job_id: str, status: str, error: Optional[str] = None) -> None:
    if _pool is None:
        return
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE jobs SET status = $2, error_message = $3, updated_at = now() WHERE id = $1",
            job_id,
            status,
            error,
        )


async def get_job(job_id: str) -> Optional[dict[str, object]]:
    if _pool is None:
        return None
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        return None  # malformed id: treat as not found, not as a 500
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, repo_url, commit_sha, status, error_message FROM jobs WHERE id = $1", parsed
        )
    return dict(row) if row else None


async def job_count() -> int:
    """Test helper: how many jobs exist (proves the schema was created)."""
    if _pool is None:
        return 0
    async with _pool.acquire() as conn:
        return int(await conn.fetchval("SELECT count(*) FROM jobs") or 0)
