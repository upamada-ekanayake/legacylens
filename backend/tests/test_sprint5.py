"""V5: CI guardrail, onboarding summary, saved reports."""

import os
import time
import uuid
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from httpx import AsyncClient as REAL_ASYNC_CLIENT

from app import ci_check, db, github_fetcher
from app.main import app
from app.onboarding import get_onboarding_summary
from app.parser import build_graph

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "legacylens-check.yml"
client = TestClient(app)


# --------------------------------------------------------------------------- CI guardrail


def _red_cycle() -> str:
    return "from b import helper\n\n\ndef run():\n    return helper()\n"


def test_ci_check_fails_when_a_cycle_is_introduced(monkeypatch, capsys) -> None:
    base = {"a.py": "def helper():\n    return 1\n", "b.py": "from a import helper\n"}
    head = _red_cycle(), "from a import run\n\n\ndef helper():\n    return 1\n"
    head = {"a.py": head[0], "b.py": head[1]}
    monkeypatch.setattr(ci_check, "changed_paths", lambda root, b, h, max_files=500: ["a.py", "b.py"])
    monkeypatch.setattr(ci_check, "read_base", lambda root, ref, names: base)
    monkeypatch.setattr(ci_check, "read_head", lambda root, names: head)

    assert ci_check.main(["--repo-path", ".", "--base-sha", "base"]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "cycle" in out


def test_ci_check_passes_when_nothing_worse(monkeypatch, capsys) -> None:
    files = {"a.py": "def helper():\n    return 1\n", "b.py": "from a import helper\n"}
    monkeypatch.setattr(ci_check, "changed_paths", lambda root, b, h, max_files=500: ["a.py", "b.py"])
    monkeypatch.setattr(ci_check, "read_base", lambda root, ref, names: files)
    monkeypatch.setattr(ci_check, "read_head", lambda root, names: files)
    assert ci_check.main(["--repo-path", ".", "--base-sha", "base"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_ci_check_flags_new_high_risk_untested_file(monkeypatch, capsys) -> None:
    base = {"core.py": "def run():\n    ...\n"}
    head = dict(base, **{"web/api.py": "from core import run\n", "web/ui.py": "from core import run\n"})
    # core.py now has two dependents: score 40 is below 60, so drive it with a third dependent
    head["web/extra.py"] = "from core import run\n"
    monkeypatch.setattr(ci_check, "changed_paths", lambda root, b, h, max_files=500: sorted(head))
    monkeypatch.setattr(ci_check, "read_base", lambda root, ref, names: base)
    monkeypatch.setattr(ci_check, "read_head", lambda root, names: head)
    code = ci_check.main(["--repo-path", ".", "--base-sha", "base"])
    assert code == 1
    assert "high-risk" in capsys.readouterr().out


def test_workflow_yaml_is_valid_and_wired() -> None:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    # PyYAML 1.1 reads the unquoted `on:` key as True.
    trigger = document.get("on", document.get(True))
    assert "pull_request" in trigger
    job = document["jobs"]["legacylens"]
    assert job["runs-on"] == "ubuntu-latest"
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "python -m app.ci_check" in text
    assert "actions/github-script" in text
    assert "pull_request.base.sha" in text and "pull_request.head.sha" in text


# --------------------------------------------------------------------------- onboarding


def _summary_graph():
    files = {
        "core/db.py": "VALUE = 1\n",
        "app/api.py": "from core.db import VALUE\n",
        "app/web.py": "from core.db import VALUE\n",
        "app/jobs.py": "from core.db import VALUE\n",
        "loop/a.py": "from loop.b import b\n",
        "loop/b.py": "from loop.a import a\n",
    }
    nodes, edges, cycles = build_graph(files)
    return __import__("app.models", fromlist=["GraphPayload"]).GraphPayload(
        source_type="github", repo_name="t/onboard", nodes=nodes, edges=edges, cycles=cycles
    )


def test_onboarding_summary_names_the_riskiest_file_and_the_cycle() -> None:
    summary = get_onboarding_summary(_summary_graph())
    assert summary["files"] == 6
    assert summary["riskiest"][0]["path"] == "core/db.py"
    assert summary["riskiest"][0]["risk_score"] == 60
    assert summary["riskiest"][0]["direct"] == 3
    assert summary["cycles"] and set(summary["cycles"][0]["files"]) == {"loop/a.py", "loop/b.py"}
    assert summary["entry_points"][0] == {"path": "core/db.py", "imported_by": 3, "symbols": 1}


# --------------------------------------------------------------------------- saved reports


def _mock_github(monkeypatch, handler: httpx.MockTransport) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(github_fetcher.httpx, "AsyncClient", lambda **kw: REAL_ASYNC_CLIENT(transport=handler, **kw))


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="saved reports need Postgres")
def test_saved_report_round_trip_without_github(monkeypatch) -> None:
    sha = uuid.uuid4().hex
    name = f"my-test-report-{uuid.uuid4().hex[:6]}"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/commits/" in url and "/git/" not in url:
            return httpx.Response(200, json={"sha": sha})
        if "/commits?" in url:
            return httpx.Response(200, json=[])
        if "/git/trees/" in url:
            return httpx.Response(200, json={"tree": [{"path": "pkg/a.py", "type": "blob", "size": 20}], "truncated": False})
        if url.startswith("https://raw.githubusercontent.com/"):
            return httpx.Response(200, text="VALUE = 1\n")
        if "/repos/" in url:
            return httpx.Response(200, json={"default_branch": "main"})
        return httpx.Response(404, json={})

    _mock_github(monkeypatch, httpx.MockTransport(handler))
    repo = f"https://github.com/test/reports-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as live:
        job = live.post("/api/analyze", json={"repo_url": repo, "async_job": True}).json()
        for _ in range(200):
            status = live.get(f"/api/jobs/{job['job_id']}").json()
            if status["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert status["status"] == "done", status

        saved = live.post("/api/save-report", json={"commit_sha": sha, "report_name": name, "is_public": False})
        assert saved.status_code == 200, saved.text
        assert live.get(f"/api/reports/{name}").status_code == 404  # private: link alone is not enough

        assert live.post("/api/save-report", json={"commit_sha": sha, "report_name": name, "is_public": True}).status_code == 200

        def no_network(**kwargs):  # noqa: ANN003, ANN202 - any GitHub call is a failure here
            raise AssertionError("loading a saved report must not call GitHub")

        monkeypatch.setattr(github_fetcher.httpx, "AsyncClient", no_network)
        graph = live.get(f"/api/reports/{name}")
        assert graph.status_code == 200, graph.text
        assert graph.json()["nodes"][0]["id"] == "pkg/a.py"
        assert graph.json()["repo_name"].endswith(repo.split("/")[-1])


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="saved reports need Postgres")
def test_save_report_for_unknown_commit_is_404() -> None:
    with TestClient(app) as live:
        response = live.post(
            "/api/save-report", json={"commit_sha": uuid.uuid4().hex, "report_name": f"missing-{uuid.uuid4().hex[:6]}"}
        )
    assert response.status_code == 404


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="saved reports need Postgres")
def test_unknown_report_is_404() -> None:
    with TestClient(app) as live:
        assert live.get(f"/api/reports/no-such-report-{uuid.uuid4().hex[:6]}").status_code == 404


def test_sql_scan_stays_linear_on_quote_heavy_source() -> None:
    from app.parser import sql_tables

    noisy = "const s = \"" * 3_000  # thousands of unclosed quotes used to take seconds
    assert sql_tables(noisy) == set()
    assert sql_tables("db.query(\"SELECT * FROM users WHERE id = 1\")") == {"users"}
