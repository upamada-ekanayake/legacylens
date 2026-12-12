"""V2 job flow against a real Postgres: schema init, cache miss -> pending -> done, then cache hit.

Skipped unless DATABASE_URL points at a database (CI and local runs without Postgres stay green):

    DATABASE_URL=postgresql://user:pass@127.0.0.1:5432/db pytest tests/test_jobs.py
"""

import os
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app import github_fetcher
from app.main import app

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL", "").strip(), reason="DATABASE_URL not set")

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _mock_github(monkeypatch: pytest.MonkeyPatch, handler: httpx.MockTransport) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        github_fetcher.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(transport=handler, **kw)
    )


def _repo_with_two_files(monkeypatch: pytest.MonkeyPatch, sha: str) -> tuple[str, dict[str, int]]:
    calls = {"raw": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/commits/" in url and "/git/" not in url:
            last = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            if last == "HEAD":
                return httpx.Response(200, json={"sha": sha})
            # churn: each commit lists the files it touched
            return httpx.Response(200, json={"files": [{"filename": "a.py" if last == "c1" else "b.py"}]})
        if "/commits?" in url:
            return httpx.Response(200, json=[{"sha": "c1"}, {"sha": "c2"}])
        if "/repos/" in url and "/git/" not in url and "/contents/" not in url:
            return httpx.Response(200, json={"default_branch": "main"})
        if "/git/trees/" in url:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "a.py", "type": "blob", "size": 20},
                        {"path": "b.py", "type": "blob", "size": 20},
                        {"path": "tests/test_a.py", "type": "blob", "size": 20},
                    ],
                    "truncated": False,
                },
            )
        if url.startswith("https://raw.githubusercontent.com/"):
            calls["raw"] += 1
            if url.endswith("a.py"):
                return httpx.Response(200, text="import b\n")
            if url.endswith("test_a.py"):
                return httpx.Response(200, text="Y = 2\n")
            return httpx.Response(200, text="VALUE = 1\n")
        return httpx.Response(404, json={})

    _mock_github(monkeypatch, httpx.MockTransport(handler))
    return f"https://github.com/test/repo-{uuid.uuid4().hex[:10]}", calls


def _poll(client: TestClient, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/jobs/{job_id}").json()
        if body.get("status") in ("done", "failed"):
            return body
        time.sleep(0.1)
    return body


def test_schema_init_and_job_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    sha = uuid.uuid4().hex
    repo, calls = _repo_with_two_files(monkeypatch, sha)

    # The context manager runs the lifespan: pool + schema creation.
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}  # schema init did not crash the app

        first = client.post("/api/analyze", json={"repo_url": repo, "async_job": True})
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["status"] == "pending" and body["job_id"] and body["commit_sha"] == sha

        finished = _poll(client, body["job_id"])
        assert finished["status"] == "done", finished
        assert finished["commit_sha"] == sha
        nodes = {n["path"]: n for n in finished["graph"]["nodes"]}
        assert set(nodes) == {"a.py", "b.py", "tests/test_a.py"}
        assert finished["graph"]["edges"][0]["source"] == "a.py"
        # Gate 2: path-based test detection and churn from the commit history reach the snapshot.
        assert nodes["tests/test_a.py"]["is_test"] is True
        assert nodes["a.py"]["is_test"] is False
        assert nodes["a.py"]["churn_count"] >= 1

        downloads_after_first_run = calls["raw"]
        assert downloads_after_first_run == 3

        # Cache hit: same repo and commit must be served from Postgres, with no file downloads at all.
        start = time.perf_counter()
        second = client.post("/api/analyze", json={"repo_url": repo, "async_job": True})
        elapsed = time.perf_counter() - start
        cached = second.json()
        assert second.status_code == 200
        assert cached["status"] == "done", cached
        assert cached["graph"]["nodes"] and cached["commit_sha"] == sha
        assert calls["raw"] == downloads_after_first_run, "cache hit read files from GitHub"
        assert elapsed < 2.0


def test_incremental_reanalysis_downloads_only_changed_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gate 4: commit B downloads only the changed file, not the whole repo."""
    repo = f"https://github.com/test/inc-{uuid.uuid4().hex[:10]}"
    sha_a, sha_b = uuid.uuid4().hex, uuid.uuid4().hex
    calls = {"raw": 0}
    state = {"head": sha_a}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/compare/" in url:
            return httpx.Response(200, json={"status": "ahead", "files": [{"filename": "b.py", "status": "modified"}]})
        if "/commits/" in url and "/git/" not in url:
            last = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            if last == "HEAD":
                return httpx.Response(200, json={"sha": state["head"]})
            return httpx.Response(200, json={"files": [{"filename": "a.py"}]})
        if "/commits?" in url:
            return httpx.Response(200, json=[{"sha": "c1"}])
        if "/repos/" in url and "/git/" not in url and "/contents/" not in url and "/commits" not in url:
            return httpx.Response(200, json={"default_branch": "main"})
        if "/git/trees/" in url:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "a.py", "type": "blob", "size": 20},
                        {"path": "b.py", "type": "blob", "size": 20},
                    ],
                    "truncated": False,
                },
            )
        if url.startswith("https://raw.githubusercontent.com/"):
            calls["raw"] += 1
            return httpx.Response(200, text="import b\n" if url.endswith("a.py") else "VALUE = 1\n")
        return httpx.Response(404, json={})

    _mock_github(monkeypatch, httpx.MockTransport(handler))

    with TestClient(app) as client:
        first = client.post("/api/analyze", json={"repo_url": repo, "async_job": True}).json()
        done_a = _poll(client, first["job_id"])
        assert done_a["status"] == "done", done_a
        assert calls["raw"] == 2, "commit A should download both files"

        state["head"] = sha_b  # a new commit on the same repo
        second = client.post("/api/analyze", json={"repo_url": repo, "async_job": True}).json()
        job_id = second.get("job_id")
        assert job_id, "expected a new job for commit B"
        done_b = _poll(client, job_id)
        assert done_b["status"] == "done", done_b
        assert {n["path"] for n in done_b["graph"]["nodes"]} == {"a.py", "b.py"}
        # 3 downloads total: 2 for commit A, then only the modified b.py for commit B.
        assert calls["raw"] == 3, "incremental run re-downloaded unchanged files"
        assert len(done_b["graph"]["nodes"]) >= 2
        assert any("Incremental" in w for w in done_b["graph"]["warnings"])


def test_compare_endpoint_finds_removed_export(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gate 4: commit B removes `helper()`; /api/compare names it and the file that imported it."""
    repo = f"https://github.com/test/cmp-{uuid.uuid4().hex[:10]}"
    sha_a, sha_b = uuid.uuid4().hex, uuid.uuid4().hex
    state = {"head": sha_a}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/compare/" in url:
            return httpx.Response(200, json={"status": "ahead", "files": [{"filename": "a.py", "status": "modified"}]})
        if "/commits/" in url and "/git/" not in url:
            last = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            if last == "HEAD":
                return httpx.Response(200, json={"sha": state["head"]})
            return httpx.Response(200, json={"files": []})
        if "/commits?" in url:
            return httpx.Response(200, json=[])
        if "/repos/" in url and "/git/" not in url and "/contents/" not in url:
            return httpx.Response(200, json={"default_branch": "main"})
        if "/git/trees/" in url:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "a.py", "type": "blob", "size": 30},
                        {"path": "b.py", "type": "blob", "size": 30},
                    ],
                    "truncated": False,
                },
            )
        if url.startswith("https://raw.githubusercontent.com/"):
            if url.endswith("b.py"):
                return httpx.Response(200, text="from a import helper, kept\n\ndef use():\n    return helper()\n")
            if sha_a in url:
                return httpx.Response(200, text="def helper():\n    return 1\n\ndef kept():\n    return 2\n")
            return httpx.Response(200, text="def kept():\n    return 2\n")
        return httpx.Response(404, json={})

    _mock_github(monkeypatch, httpx.MockTransport(handler))
    with TestClient(app) as client:
        first = client.post("/api/analyze", json={"repo_url": repo, "async_job": True}).json()
        assert _poll(client, first["job_id"])["status"] == "done"

        state["head"] = sha_b
        second = client.post("/api/analyze", json={"repo_url": repo, "async_job": True}).json()
        assert _poll(client, second["job_id"])["status"] == "done"

        report = client.get(f"/api/compare?from={sha_a}&to={sha_b}")
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["changes"] == [
            {"removed_symbol": "helper", "defined_in": "a.py", "broken_importers": ["b.py"]}
        ]


def test_compare_without_snapshots_returns_404() -> None:
    with TestClient(app) as client:
        response = client.get("/api/compare?from=deadbeef&to=feedface")
        assert response.status_code == 404
        assert "No saved snapshot" in response.json()["detail"]


def test_unknown_job_returns_404() -> None:
    with TestClient(app) as client:
        response = client.get(f"/api/jobs/{uuid.uuid4()}")
        assert response.status_code == 404
        assert "Unknown job_id" in response.json()["detail"]


def test_async_flag_still_accepts_sync_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without `async_job`, POST /api/analyze keeps the V1 GraphPayload answer."""
    sha = uuid.uuid4().hex
    repo, _ = _repo_with_two_files(monkeypatch, sha)
    with TestClient(app) as client:
        body = client.post("/api/analyze", json={"repo_url": repo}).json()
        assert body["source_type"] == "github"
        assert body["nodes"]
