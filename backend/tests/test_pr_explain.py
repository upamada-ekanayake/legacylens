"""V4 PR explanation: changed files from GitHub, dependents from the parsed graph, focused prompt.

Network is mocked with httpx.MockTransport; the LLM is replaced by a test double.
"""

import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient as REAL_ASYNC_CLIENT

from app import agent_engine, github_fetcher
from app.main import app
from app.models import CodeEdge, CodeNode, GraphPayload

client = TestClient(app)

BASE = "a" * 40
HEAD = "b" * 40


def _file(node_id: str) -> CodeNode:
    return CodeNode(id=node_id, label=node_id.split("/")[-1], path=node_id)


def _repo_graph() -> GraphPayload:
    """app/main.py imports svc/auth.py; docs/readme.md is unrelated noise."""
    return GraphPayload(
        source_type="github",
        repo_name="t/pr",
        nodes=[_file("svc/auth.py"), _file("app/main.py"), _file("docs/readme.md")],
        edges=[CodeEdge(source="app/main.py", target="svc/auth.py", relation="imports", symbols=["login"])],
    )


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    agent_engine.clear_answer_cache()


def _mock_github(monkeypatch: pytest.MonkeyPatch, handler: httpx.MockTransport) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(github_fetcher.httpx, "AsyncClient", lambda **kw: REAL_ASYNC_CLIENT(transport=handler, **kw))


def _transport(diff_status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/pulls/" in url:
            return httpx.Response(200, json={"title": "Fix auth", "base": {"sha": BASE}, "head": {"sha": HEAD}})
        if "/compare/" in url:
            if diff_status != 200:
                return httpx.Response(diff_status, json={"message": "nope"})
            return httpx.Response(
                200,
                json={
                    "status": "ahead",
                    "files": [
                        {"filename": "svc/auth.py", "status": "modified"},
                        {"filename": "svc/removed.py", "status": "removed"},
                        {"filename": "untracked/other.rs", "status": "added"},
                    ],
                },
            )
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def _provider() -> agent_engine.Provider:
    return agent_engine.Provider("openai", "test-key", "test-model")


def test_explain_pr_feeds_changed_files_and_dependents_to_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []

    async def fake_call(provider, system, user):  # noqa: ANN001, ANN202 - test double
        prompts.append(user)
        return "This PR changes `svc/auth.py`; `app/main.py` depends on it."

    _mock_github(monkeypatch, _transport())
    monkeypatch.setattr(agent_engine, "_call_llm", fake_call)
    monkeypatch.setattr("app.main.get_provider", _provider)

    response = client.post(
        "/api/ai/explain-pr",
        json={
            "repo_url": f"https://github.com/test/pr-{uuid.uuid4().hex[:8]}",
            "pr_number": 7,
            "graph": _repo_graph().model_dump(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True and body["fallback"] is False
    assert body["changed_files"] == [
        {
            "path": "svc/auth.py",
            "risk_score": 20,
            "direct_dependents": ["app/main.py"],
            "transitive_dependents": [],
        }
    ]
    assert body["removed_paths"] == ["svc/removed.py"]
    assert "app/main.py" in body["referenced_nodes"]

    assert len(prompts) == 1
    prompt = prompts[0]
    assert "Fix auth" in prompt
    assert "svc/auth.py" in prompt and "app/main.py" in prompt
    assert "docs/readme.md" not in prompt  # unrelated files are not sent
    assert "Files (id [risk]" not in prompt


def test_explain_pr_falls_back_to_graph_facts_when_the_model_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing_call(provider, system, user):  # noqa: ANN001, ANN202 - test double
        raise agent_engine.LLMError("The AI provider rate limit or quota was reached.", transient=True, rate_limited=True)

    _mock_github(monkeypatch, _transport())
    monkeypatch.setattr(agent_engine, "_call_llm", failing_call)
    monkeypatch.setattr("app.main.get_provider", _provider)

    response = client.post(
        "/api/ai/explain-pr",
        json={
            "repo_url": f"https://github.com/test/pr-{uuid.uuid4().hex[:8]}",
            "from_sha": BASE,
            "to_sha": HEAD,
            "graph": _repo_graph().model_dump(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["fallback"] is True
    assert "app/main.py" in body["answer"]
    assert "svc/removed.py" in body["answer"]
    assert body["changed_files"][0]["path"] == "svc/auth.py"


def test_explain_pr_needs_a_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_github(monkeypatch, _transport())
    monkeypatch.setattr("app.main.get_provider", _provider)
    response = client.post(
        "/api/ai/explain-pr",
        json={"repo_url": "https://github.com/test/nograph", "from_sha": BASE, "to_sha": HEAD},
    )
    assert response.status_code == 409
    assert "No parsed graph" in response.json()["detail"]


def test_explain_pr_reports_a_missing_diff(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_github(monkeypatch, _transport(diff_status=404))
    monkeypatch.setattr("app.main.get_provider", _provider)
    response = client.post(
        "/api/ai/explain-pr",
        json={
            "repo_url": "https://github.com/test/nodiff",
            "from_sha": BASE,
            "to_sha": HEAD,
            "graph": _repo_graph().model_dump(),
        },
    )
    assert response.status_code == 502
    assert "diff" in response.json()["detail"]


def test_explain_pr_without_a_provider_still_lists_the_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_github(monkeypatch, _transport())
    monkeypatch.setattr("app.main.get_provider", lambda: None)
    response = client.post(
        "/api/ai/explain-pr",
        json={
            "repo_url": f"https://github.com/test/pr-{uuid.uuid4().hex[:8]}",
            "from_sha": BASE,
            "to_sha": HEAD,
            "graph": _repo_graph().model_dump(),
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["changed_files"][0]["direct_dependents"] == ["app/main.py"]
    assert "no API key" in body["answer"].lower() or "unavailable" in body["answer"].lower()
