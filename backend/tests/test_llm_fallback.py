"""Transient LLM failures (429/quota, timeout) fall back to a graph-grounded answer; config errors don't."""

from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine
from app.main import app
from app.parser import build_graph
from app.sample_data import get_sample_graph

client = TestClient(app)
_REAL_ASYNC_CLIENT = httpx.AsyncClient
OPENAI_OK = {"choices": [{"message": {"content": "Live answer: `backend/auth.py` is used by `backend/routes.py`."}}]}


@pytest.fixture
def openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-fake-1234567890")


def _provider(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> list[int]:
    """Route the real _call_llm through a mock transport; returns a list that counts provider calls."""
    calls: list[int] = []

    def counting(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return handler(request)

    transport = httpx.MockTransport(counting)
    monkeypatch.setattr(agent_engine.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(transport=transport, **kw))
    return calls


def _ask(**extra: object) -> dict:
    payload = {"question": "What breaks if backend/auth.py changes?", "graph": get_sample_graph().model_dump(), **extra}
    response = client.post("/api/ask", json=payload)
    assert response.status_code == 200
    return response.json()


def test_429_returns_grounded_deterministic_fallback(openai_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _provider(monkeypatch, lambda r: httpx.Response(429, json={"error": {"message": "quota exceeded"}}))
    body = _ask(selected_node_id="backend/auth.py")

    assert body["fallback"] is True
    assert body["available"] is True and body["error"] is None
    assert body["agent_trace"][-1] == agent_engine.FALLBACK_TRACE
    assert body["agent_trace"][-1].startswith("Deterministic fallback (LLM quota/rate-limited")
    answer = body["answer"]
    assert "rate limit or quota was reached" in answer
    assert "- Direct: `backend/routes.py` uses `AuthError`, `require_session`" in answer
    assert "- Transitive: `frontend/CheckoutView.tsx`, `frontend/apiClient.ts`" in answer
    assert "**Circular dependencies:** none detected" in answer
    assert "**Safe refactoring order** (dependencies first): `backend/auth.py` → `backend/billing.py` → `backend/routes.py`" in answer
    sample_ids = {n.id for n in get_sample_graph().nodes}
    assert body["referenced_nodes"][:2] == ["backend/auth.py", "backend/routes.py"]
    assert set(body["referenced_nodes"]) <= sample_ids  # clickable citations, all real files
    assert len(calls) == 2  # both specialist agents tried; narrative never ran

    second = _ask(selected_node_id="backend/auth.py")
    assert second["fallback"] is True
    assert not second["agent_trace"][0].startswith("cache: hit")  # fallback answers are never cached
    assert len(calls) == 4  # live LLM retried


def test_fallback_clears_once_provider_recovers(openai_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    state = {"limited": True}
    _provider(monkeypatch, lambda r: httpx.Response(429) if state["limited"] else httpx.Response(200, json=OPENAI_OK))
    assert _ask()["fallback"] is True
    state["limited"] = False
    live = _ask()
    assert live["fallback"] is False and live["answer"].startswith("Live answer")
    assert _ask()["agent_trace"][0].startswith("cache: hit")  # only the live answer is cached


def test_timeout_and_5xx_also_fall_back(openai_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    _provider(monkeypatch, timeout)
    assert _ask()["fallback"] is True
    _provider(monkeypatch, lambda r: httpx.Response(503))
    body = _ask()
    assert body["fallback"] is True and "temporarily unavailable (503)" in body["answer"]


def test_config_errors_keep_readable_error_without_fallback(openai_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _provider(monkeypatch, lambda r: httpx.Response(401))
    body = _ask()
    assert body["fallback"] is False
    assert body["error"] == "The AI provider rejected the configured API key."


def test_missing_key_behavior_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    calls = _provider(monkeypatch, lambda r: httpx.Response(429))
    body = _ask()
    assert body == {
        "answer": "AI Q&A unavailable — no API key configured.",
        "referenced_nodes": [],
        "agent_trace": None,
        "available": False,
        "error": None,
        "fallback": False,
    }
    assert calls == []


def test_cycle_questions_lead_with_cycles(openai_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _provider(monkeypatch, lambda r: httpx.Response(429))
    nodes, edges, cycles = build_graph({"a.py": "import b", "b.py": "import a", "c.py": "import a"})
    graph = {"source_type": "github", "repo_name": "o/cyc", "nodes": [n.model_dump() for n in nodes],
             "edges": [e.model_dump() for e in edges], "cycles": [c.model_dump() for c in cycles]}
    body = client.post("/api/ask", json={"question": "How do I break circular cycles?", "graph": graph}).json()
    sections = body["answer"].split("\n\n")
    assert sections[1].startswith("**Circular dependencies (1):**")
    assert "`a.py`, `b.py`: 2 imports inside the loop" in sections[1]
    assert "together: `a.py`, `b.py`" in body["answer"]
    assert body["referenced_nodes"] == ["a.py", "b.py", "c.py"]
