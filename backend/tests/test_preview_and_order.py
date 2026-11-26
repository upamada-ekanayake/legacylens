import pytest
from fastapi.testclient import TestClient

from app import agent_engine, parser
from app.graph_engine import dependency_order
from app.main import app
from app.parser import build_graph, source_preview
from app.sample_data import SAMPLE_FILES, get_sample_graph

client = TestClient(app)


def test_sample_nodes_carry_verbatim_source_preview() -> None:
    graph = get_sample_graph()
    for node in graph.nodes:
        assert node.source_preview == SAMPLE_FILES[node.id].rstrip("\n")
        assert node.source_preview_truncated is False
    auth = next(n for n in graph.nodes if n.id == "backend/auth.py")
    verify = next(s for s in auth.symbols if s.name == "verify_jwt")
    assert auth.source_preview.split("\n")[verify.line - 1].startswith("def verify_jwt(")  # line numbers line up


def test_source_preview_caps_lines_chars_and_minified_lines() -> None:
    text, truncated = source_preview("\n".join(f"x{i} = {i}" for i in range(1000)))
    assert truncated and len(text.split("\n")) == parser.PREVIEW_MAX_LINES
    text, truncated = source_preview("a = 1\r\n" + "b" * 5000 + "\r\nc = 3\r\n")
    lines = text.split("\n")
    assert truncated and lines[0] == "a = 1" and lines[1].endswith(" …") and len(lines[1]) < 500 and lines[2] == "c = 3"
    assert source_preview("") == ("", False)


def test_graph_wide_preview_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser, "PREVIEW_TOTAL_CHARS", 30)
    nodes, _, _ = build_graph({"a.py": "A = 1\n" * 4, "b.py": "B = 2\n" * 4, "c.py": "C = 3\n" * 4})
    previews = {n.id: n.source_preview for n in nodes}
    assert previews["a.py"] and previews["b.py"] is None  # budget spent after a.py (5 lines x 6 chars)
    assert all(n.source_preview_truncated for n in nodes if n.source_preview is None)


def test_impact_and_ask_accept_nodes_without_preview() -> None:
    graph = get_sample_graph().model_dump()
    for node in graph["nodes"]:
        node.pop("source_preview")
        node.pop("source_preview_truncated")
    body = client.post("/api/impact", json={"target_id": "backend/auth.py", "nodes": graph["nodes"], "edges": graph["edges"]}).json()
    assert body["direct_impacts"] == ["backend/routes.py"]


def test_dependency_order_puts_dependencies_first_and_groups_cycles() -> None:
    graph = get_sample_graph()
    assert dependency_order(graph.nodes, graph.edges) == [
        ["backend/auth.py"],
        ["backend/billing.py"],
        ["backend/routes.py"],
        ["frontend/apiClient.ts"],
        ["frontend/CheckoutView.tsx"],
    ]
    nodes, edges, _ = build_graph({"a.py": "import b", "b.py": "import a", "c.py": "import a", "d.py": "X = 1"})
    assert dependency_order(nodes, edges) == [["a.py", "b.py"], ["d.py"], ["c.py"]]


def test_agent_fact_sheet_includes_computed_refactor_order(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-fake-1234567890")
    prompts: list[str] = []

    async def fake_llm(provider: agent_engine.Provider, system: str, user: str) -> str:
        prompts.append(user)
        return "Start with `backend/auth.py`."

    monkeypatch.setattr(agent_engine, "_call_llm", fake_llm)
    client.post("/api/ask", json={"question": "Dependency-first refactoring order?", "graph": get_sample_graph().model_dump()})
    assert "(each file depends only on earlier ones): 1. backend/auth.py; 2. backend/billing.py; 3. backend/routes.py" in prompts[0]
    assert "def verify_jwt" not in prompts[0]  # source text is never sent to the LLM
