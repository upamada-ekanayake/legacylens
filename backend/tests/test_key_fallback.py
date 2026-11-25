"""GEMINI_API_KEY_FALLBACK: a rate-limited primary key is retried once with the fallback key."""

import json
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine
from app.main import app
from app.sample_data import get_sample_graph

client = TestClient(app)
_REAL_ASYNC_CLIENT = httpx.AsyncClient
PRIMARY = "AIza-primary-test-0000000000"
SECOND = "AIza-second-test-1111111111"
GEMINI_OK = {"candidates": [{"content": {"parts": [{"text": "Changing `backend/auth.py` affects `backend/routes.py`."}]}}]}


@pytest.fixture
def gemini_env(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    # backend/.env is loaded at import time; isolate from the developer's real keys.
    for var in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GEMINI_API_KEY_FALLBACK", "GEMINI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", PRIMARY)

    def set_fallback(value: str) -> None:
        monkeypatch.setenv("GEMINI_API_KEY_FALLBACK", value)

    return set_fallback


def _mock(monkeypatch: pytest.MonkeyPatch, status_for_key: dict[str, int]) -> list[str]:
    """Answer each Gemini call by the key it used; returns the keys in call order."""
    used: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["x-goog-api-key"]
        used.append(key)
        status = status_for_key[key]
        if status == 200:
            return httpx.Response(200, json=GEMINI_OK)
        return httpx.Response(status, json={"error": {"message": "RESOURCE_EXHAUSTED"}})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(agent_engine.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(transport=transport, **kw))
    return used


def _ask(question: str) -> dict:
    response = client.post("/api/ask", json={"question": question, "graph": get_sample_graph().model_dump()})
    assert response.status_code == 200
    return response.json()


def test_default_gemini_model_is_2_5_flash(gemini_env: Callable[[str], None]) -> None:
    provider = agent_engine.get_provider()
    assert provider is not None and provider.name == "gemini" and provider.model == "gemini-2.5-flash"
    assert provider.fallback_key is None


def test_rate_limited_primary_retries_with_fallback_key(gemini_env: Callable[[str], None], monkeypatch: pytest.MonkeyPatch) -> None:
    gemini_env(SECOND)
    used = _mock(monkeypatch, {PRIMARY: 429, SECOND: 200})
    body = _ask("Key fallback: what depends on backend/auth.py?")

    assert body["fallback"] is False and body["error"] is None
    assert "backend/routes.py" in body["referenced_nodes"]
    # each of the 3 agent calls: primary once (429), then the fallback key once
    assert used.count(PRIMARY) == 3 and used.count(SECOND) == 3
    trace = " ".join(body["agent_trace"])
    assert "retrying once with GEMINI_API_KEY_FALLBACK" in trace
    assert PRIMARY not in trace and SECOND not in trace  # keys never leak into the trace


def test_both_keys_rate_limited_falls_back_to_deterministic(gemini_env: Callable[[str], None], monkeypatch: pytest.MonkeyPatch) -> None:
    gemini_env(SECOND)
    used = _mock(monkeypatch, {PRIMARY: 429, SECOND: 429})
    body = _ask("Key fallback: both keys exhausted?")

    assert body["fallback"] is True
    assert body["agent_trace"][-1] == agent_engine.FALLBACK_TRACE
    assert used.count(SECOND) == 2  # retried once per specialist, never looped; narrative skipped


def test_no_fallback_key_means_no_retry(gemini_env: Callable[[str], None], monkeypatch: pytest.MonkeyPatch) -> None:
    used = _mock(monkeypatch, {PRIMARY: 429})
    body = _ask("Key fallback: no second key configured?")
    assert body["fallback"] is True and used == [PRIMARY, PRIMARY]


def test_non_rate_limit_errors_do_not_use_fallback_key(gemini_env: Callable[[str], None], monkeypatch: pytest.MonkeyPatch) -> None:
    gemini_env(SECOND)
    used = _mock(monkeypatch, {PRIMARY: 503, SECOND: 200})
    body = _ask("Key fallback: provider outage?")
    assert body["fallback"] is True and SECOND not in used


def test_placeholder_or_duplicate_fallback_key_is_ignored(gemini_env: Callable[[str], None]) -> None:
    gemini_env("your-gemini-key-here")
    assert agent_engine.get_provider().fallback_key is None
    gemini_env(PRIMARY)
    assert agent_engine.get_provider().fallback_key is None


def test_timeout_does_not_use_fallback_key_and_never_leaks_keys(
    gemini_env: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    gemini_env(SECOND)
    used: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        used.append(request.headers["x-goog-api-key"])
        raise httpx.ReadTimeout("slow provider", request=request)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(agent_engine.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(transport=transport, **kw))
    body = _ask("Key fallback: provider times out?")

    assert body["fallback"] is True and body["error"] is None
    assert SECOND not in used and used == [PRIMARY, PRIMARY]  # one try per specialist, no key swap
    assert "timed out" in " ".join(body["agent_trace"])
    dumped = json.dumps(body)
    assert PRIMARY not in dumped and SECOND not in dumped
