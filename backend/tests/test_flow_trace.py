"""V4 flow tracing: shortest path search, prompt isolation, and the trace_flow intent.

The path is a graph heuristic: it does not model runtime conditions.
"""

import pytest
from fastapi.testclient import TestClient

from app import agent_engine
from app.agent_engine import build_flow_context, build_flow_fallback
from app.graph_engine import find_flow_path, flow_targets
from app.main import app
from app.models import CodeEdge, CodeNode, GraphPayload

client = TestClient(app)


def _file(node_id: str) -> CodeNode:
    return CodeNode(id=node_id, label=node_id.split("/")[-1], path=node_id)


def _db(name: str) -> CodeNode:
    return CodeNode(id=f"db:{name}", label=name, kind="dependency", node_type="db_table", path=f"db:{name}")


def _edge(source: str, target: str, relation: str = "imports") -> CodeEdge:
    return CodeEdge(source=source, target=target, relation=relation)


def _graph(nodes: list[CodeNode], edges: list[CodeEdge]) -> GraphPayload:
    return GraphPayload(source_type="github", repo_name="t/flow", nodes=nodes, edges=edges)


CHECKOUT = _graph(
    [_file("web/Checkout.ts"), _file("api/orders.py"), _db("users")],
    [
        _edge("web/Checkout.ts", "api/orders.py", "calls"),
        _edge("api/orders.py", "db:users", "uses"),
    ],
)


def test_find_flow_path_returns_the_exact_sequence() -> None:
    flow = find_flow_path(CHECKOUT.nodes, CHECKOUT.edges, "web/Checkout.ts", "db:users")
    assert flow is not None
    assert [step.id for step in flow.steps] == ["web/Checkout.ts", "api/orders.py", "db:users"]
    assert [step.via for step in flow.steps] == [None, "calls", "uses"]
    assert flow.start_id == "web/Checkout.ts" and flow.target_id == "db:users"
    assert flow.steps[-1].node_type == "db_table"
    assert "Runtime conditions are not modelled" in flow.note


def test_friendly_target_words_resolve_node_types() -> None:
    nodes = [
        _file("web/App.ts"),
        _db("orders"),
        CodeNode(id="config:DB_HOST", label="DB_HOST", kind="dependency", node_type="config_key", path="config:DB_HOST"),
        _edge("web/App.ts", "db:orders", "uses"),
        _edge("web/App.ts", "config:DB_HOST", "uses"),
    ]
    graph = _graph(nodes[:3], nodes[3:])
    assert flow_targets(graph.nodes, "database") == {"db:orders"}
    assert flow_targets(graph.nodes, "config") == {"config:DB_HOST"}
    assert [s.id for s in find_flow_path(graph.nodes, graph.edges, "web/App.ts", "database").steps] == [
        "web/App.ts",
        "db:orders",
    ]


def test_shortest_path_wins_and_unknown_nodes_return_none() -> None:
    nodes = [_file("a.py"), _file("b.py"), _file("c.py"), _file("d.py")]
    edges = [
        _edge("a.py", "b.py"),
        _edge("b.py", "c.py"),
        _edge("c.py", "d.py"),
        _edge("a.py", "d.py"),  # direct: must win
    ]
    graph = _graph(nodes, edges)
    flow = find_flow_path(graph.nodes, graph.edges, "a.py", "d.py")
    assert [s.id for s in flow.steps] == ["a.py", "d.py"]

    assert find_flow_path(graph.nodes, graph.edges, "missing.py", "d.py") is None
    assert find_flow_path(graph.nodes, graph.edges, "a.py", "nothing-like-this") is None


def test_people_cannot_trace_through_an_unreachable_node() -> None:
    graph = _graph([_file("a.py"), _file("b.py"), _db("users")], [_edge("b.py", "db:users", "uses")])
    assert find_flow_path(graph.nodes, graph.edges, "a.py", "database") is None


def test_path_depth_is_bounded() -> None:
    nodes = [_file(f"f{i}.py") for i in range(10)]
    edges = [_edge(f"f{i}.py", f"f{i + 1}.py") for i in range(9)]
    graph = _graph(nodes, edges)
    assert find_flow_path(graph.nodes, graph.edges, "f0.py", "f9.py", max_steps=3) is None
    assert find_flow_path(graph.nodes, graph.edges, "f0.py", "f9.py", max_steps=12) is not None


def test_prompt_holds_only_the_path_not_the_whole_graph() -> None:
    nodes = [_file("web/Checkout.ts"), _file("api/orders.py"), _db("users")]
    nodes += [_file(f"unrelated/file_{i}.py") for i in range(60)]
    edges = [_edge("web/Checkout.ts", "api/orders.py", "calls"), _edge("api/orders.py", "db:users", "uses")]
    edges += [_edge(f"unrelated/file_{i}.py", "unrelated/file_0.py") for i in range(1, 60)]
    graph = _graph(nodes, edges)

    flow = find_flow_path(graph.nodes, graph.edges, "web/Checkout.ts", "database")
    text = build_flow_context(flow)
    assert "web/Checkout.ts" in text and "api/orders.py" in text and "db:users" in text
    assert "unrelated/file_" not in text
    assert len(text) < 700  # 3 steps, not 63 nodes
    assert build_flow_context(flow).count("\n") < 10


def test_flow_fallback_lists_the_steps_without_an_llm() -> None:
    flow = find_flow_path(CHECKOUT.nodes, CHECKOUT.edges, "web/Checkout.ts", "db:users")
    answer = build_flow_fallback(flow, "rate limited")
    assert "`web/Checkout.ts` → calls → `api/orders.py`" in answer
    assert "`api/orders.py` → uses → `db:users`" in answer
    assert "runtime conditions are not modelled" in answer


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    agent_engine.clear_answer_cache()


def test_trace_flow_intent_sends_only_the_path(monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []

    async def fake_call(provider, system, user):  # noqa: ANN001, ANN202 - test double
        prompts.append(user)
        return "The checkout page reaches `db:users` through `api/orders.py`."

    monkeypatch.setattr(agent_engine, "_call_llm", fake_call)
    monkeypatch.setattr("app.main.get_provider", lambda: agent_engine.Provider("openai", "k", "m"))

    response = client.post(
        "/api/ask",
        json={
            "question": "How does checkout reach the database?",
            "intent": "trace_flow",
            "selected_node_id": "web/Checkout.ts",
            "trace_target": "database",
            "graph": CHECKOUT.model_dump(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True and body["error"] is None
    assert len(prompts) == 1
    assert "traced_flow" in prompts[0]
    assert "web/Checkout.ts" in prompts[0] and "db:users" in prompts[0]
    assert "Files (id [risk]" not in prompts[0]  # the full graph context is not sent
    assert any("full graph not sent" in line for line in body["agent_trace"])


def test_trace_flow_without_a_path_answers_from_the_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_call(provider, system, user):  # noqa: ANN001, ANN202 - test double
        raise AssertionError("the LLM must not be called when there is no path")

    monkeypatch.setattr(agent_engine, "_call_llm", fake_call)
    monkeypatch.setattr("app.main.get_provider", lambda: agent_engine.Provider("openai", "k", "m"))
    response = client.post(
        "/api/ask",
        json={
            "question": "trace",
            "intent": "trace_flow",
            "selected_node_id": "api/orders.py",
            "trace_target": "config",
            "graph": CHECKOUT.model_dump(),
        },
    )
    assert response.status_code == 200
    assert "No path" in response.json()["answer"]


def test_trace_flow_requires_a_start_and_a_target() -> None:
    response = client.post("/api/ask", json={"question": "trace", "intent": "trace_flow"})
    assert response.status_code == 422
