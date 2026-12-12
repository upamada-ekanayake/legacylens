import asyncio
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent_engine, github_fetcher
from app.cache import TTLCache
from app.graph_engine import compute_blast_radius
from app.main import app
from app.models import CodeEdge, CodeNode
from app.parser import build_graph, route_matches, strip_js_comments
from app.sample_data import SAMPLE_FILES, get_sample_graph

client = TestClient(app)
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _node(nodes: list[CodeNode], node_id: str) -> CodeNode:
    return next(n for n in nodes if n.id == node_id)


def _edge(edges: list[CodeEdge], source: str, target: str) -> CodeEdge:
    return next(e for e in edges if e.source == source and e.target == target)


def _line_of(path: str, needle: str) -> int:
    return next(i for i, line in enumerate(SAMPLE_FILES[path].splitlines(), 1) if needle in line)


# ---------------------------------------------------------------- sample graph is parsed, not hand-written


def test_sample_graph_is_built_from_parsed_source() -> None:
    graph = get_sample_graph()
    assert graph.ingestion == "sample"
    # V3 graphs also carry config/db nodes; this test is about the file-level edges.
    from app.graph_engine import file_view

    _, file_edges = file_view(graph.nodes, graph.edges)
    assert sorted((e.source, e.target, e.relation) for e in file_edges) == [
        ("backend/routes.py", "backend/auth.py", "imports"),
        ("backend/routes.py", "backend/billing.py", "imports"),
        ("frontend/CheckoutView.tsx", "frontend/apiClient.ts", "imports"),
        ("frontend/apiClient.ts", "backend/routes.py", "calls"),
    ]
    auth = _node(graph.nodes, "backend/auth.py")
    symbols = {s.name: s for s in auth.symbols}
    assert symbols["verify_jwt"].kind == "function"
    assert symbols["verify_jwt"].line == _line_of("backend/auth.py", "def verify_jwt")
    assert symbols["AuthError"].kind == "class"
    assert symbols["SESSION_TTL_SECONDS"].kind == "constant"
    assert auth.lines == len(SAMPLE_FILES["backend/auth.py"].splitlines())
    assert auth.language == "python"
    assert auth.summary == "Handles JWT token validation and session guards."
    assert set(auth.external_imports) == {"hashlib", "hmac", "time"}


def test_sample_edges_carry_matched_symbols_and_routes() -> None:
    graph = get_sample_graph()
    assert _edge(graph.edges, "backend/routes.py", "backend/auth.py").symbols == ["AuthError", "require_session"]
    assert _edge(graph.edges, "backend/routes.py", "backend/billing.py").symbols == ["ChargeProcessor"]
    assert _edge(graph.edges, "frontend/CheckoutView.tsx", "frontend/apiClient.ts").symbols == [
        "CheckoutResponse",
        "postCheckout",
    ]
    assert _edge(graph.edges, "frontend/apiClient.ts", "backend/routes.py").symbols == [
        "GET /api/invoices/{invoice_id}",
        "POST /api/checkout",
    ]
    routes = {s.name for s in _node(graph.nodes, "backend/routes.py").symbols if s.kind == "route"}
    assert routes == {"POST /api/checkout", "GET /api/invoices/{invoice_id}"}
    view = _node(graph.nodes, "frontend/CheckoutView.tsx")
    assert view.summary == "Checkout UI component triggering payment requests."
    assert {"name": "CheckoutView", "kind": "function", "exported": True}.items() <= next(
        s for s in view.symbols if s.name == "CheckoutView"
    ).model_dump().items()
    assert next(s for s in view.symbols if s.name == "PLANS").exported is False


def test_impact_reports_symbol_usage_of_direct_dependents() -> None:
    graph = get_sample_graph()
    report = compute_blast_radius("backend/auth.py", graph.nodes, graph.edges)
    assert report.direct_symbol_usage == {"backend/routes.py": ["AuthError", "require_session"]}
    body = client.post("/api/impact", json={"target_id": "backend/routes.py"}).json()
    assert body["direct_symbol_usage"] == {
        "frontend/apiClient.ts": ["GET /api/invoices/{invoice_id}", "POST /api/checkout"]
    }


# ---------------------------------------------------------------- python extraction


def test_python_symbols_all_private_prefix_routes_and_alias_uses() -> None:
    files = {
        "svc/core.py": (
            '"""Core service."""\n'
            "__all__ = ['run']\n"
            "LIMIT = 3\n"
            "def run(): ...\n"
            "def helper(): ...\n"
            "class _Hidden: ...\n"
        ),
        "svc/api.py": (
            "from flask import Blueprint\n"
            "import svc.core as core\n"
            "bp = Blueprint('api', __name__, url_prefix='/v1')\n"
            "@bp.route('/jobs/<int:job_id>', methods=['DELETE'])\n"
            "def delete_job(job_id):\n"
            "    return core.run() or core.helper() or core.missing()\n"
        ),
        "svc/broken.py": "def (:\n",
    }
    nodes, edges, _ = build_graph(files)
    core = {s.name: s for s in _node(nodes, "svc/core.py").symbols}
    assert core["run"].exported is True
    assert core["helper"].exported is False  # not in __all__
    assert core["LIMIT"].kind == "constant" and core["LIMIT"].line == 3
    api = {s.name: s for s in _node(nodes, "svc/api.py").symbols}
    assert api["DELETE /v1/jobs/<int:job_id>"].kind == "route"
    assert api["DELETE /v1/jobs/<int:job_id>"].line == 4
    # alias attribute uses are matched only against names really defined in core.py
    assert _edge(edges, "svc/api.py", "svc/core.py").symbols == ["helper", "run"]
    broken = _node(nodes, "svc/broken.py")
    assert broken.symbols == [] and broken.lines == 1


# ---------------------------------------------------------------- js / ts extraction


def test_js_ignores_comments_and_matches_named_default_namespace_imports() -> None:
    files = {
        "src/util.ts": (
            "// export function ghost() {}\n"
            "/* import { x } from './nowhere'; */\n"
            "export function format(v: number) { return `${v}`; }\n"
            "export const MAX_ITEMS = 10;\n"
            "export const parse = (s: string) => Number(s);\n"
            "export interface Options { verbose: boolean }\n"
            "export type Mode = 'a' | 'b';\n"
            "export enum Color { Red }\n"
            "function internal() {}\n"
            "export { internal as helper };\n"
            "export default class Store {}\n"
        ),
        "src/app.tsx": (
            "import Store, { format, type Options, missing } from './util';\n"
            "import * as u from './util';\n"
            "import React from 'react';\n"
            "const { MAX_ITEMS } = require('./util');\n"
            "u.parse('1'); u.notDefined();\n"
        ),
    }
    nodes, edges, _ = build_graph(files)
    util = {s.name: s for s in _node(nodes, "src/util.ts").symbols}
    assert "ghost" not in util
    assert util["format"].kind == "function" and util["format"].line == 3
    assert util["MAX_ITEMS"].kind == "constant"
    assert util["parse"].kind == "function"
    assert util["Options"].kind == "interface" and util["Mode"].kind == "type" and util["Color"].kind == "enum"
    assert util["internal"].exported is True  # via export { internal as helper }
    assert util["Store"].kind == "class"
    assert [e.target for e in edges if e.source == "src/app.tsx"] == ["src/util.ts"]  # commented import ignored
    assert _edge(edges, "src/app.tsx", "src/util.ts").symbols == ["MAX_ITEMS", "Options", "Store", "format", "parse"]
    assert _node(nodes, "src/app.tsx").external_imports == ["react"]


def test_strip_js_comments_keeps_strings_and_line_numbers() -> None:
    src = 'const u = "http://x//y"; // trailing\n/* a\nb */\nconst z = 1;'
    out = strip_js_comments(src)
    assert '"http://x//y"' in out and "trailing" not in out
    assert out.count("\n") == src.count("\n")


def test_http_route_links_respect_params_and_methods() -> None:
    assert route_matches("/api/items/{item_id}", "/api/items/{}")
    assert route_matches("/users/:id", "/users/42") is True
    assert not route_matches("/{anything}", "/{}")  # no literal segment
    assert not route_matches("/api/items", "/api/orders")
    files = {
        "server/main.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.post('/api/items')\ndef create(): ...\n",
        "web/client.ts": "export const list = () => fetch('/api/items');\n",  # GET only
    }
    _, edges, _ = build_graph(files)
    assert edges == []  # GET call must not link to a POST-only route


# ---------------------------------------------------------------- github ingestion


def _install(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> list[str]:
    seen: list[str] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)

    transport = httpx.MockTransport(recording)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        github_fetcher.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(transport=transport, **kw)
    )
    return seen


def _trees_repo(tree: list[dict], sources: dict[str, str], *, branch: str = "main", tree_status: int = 200) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(github_fetcher.RAW_ROOT):
            path = url.split(f"/{branch}/", 1)[1]
            return httpx.Response(200, text=sources.get(path, ""))
        if "/git/trees/" in url:
            if tree_status != 200:
                return httpx.Response(tree_status, json={"message": "nope"})
            return httpx.Response(200, json={"sha": "abc", "tree": tree, "truncated": False})
        if url.endswith("/repos/acme/shop"):
            return httpx.Response(200, json={"default_branch": branch})
        if "/contents" in url:
            return httpx.Response(200, json=[
                {"type": "file", "path": "only.py", "name": "only.py", "size": 5, "download_url": "https://raw.test/only.py"}
            ])
        if url == "https://raw.test/only.py":
            return httpx.Response(200, text="X = 1\n")
        return httpx.Response(404, json={})

    return handler


def test_trees_api_ingestion_respects_depth_skips_and_uses_default_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    blob = lambda p, size=10: {"path": p, "type": "blob", "size": size}  # noqa: E731
    tree = (
        [blob(f"pkg/m{i:02}.py") for i in range(55)]
        + [blob("a/b/c/d/deep_ok.py"), blob("a/b/c/d/e/too_deep.py")]
        + [blob("node_modules/lib/index.js"), blob("web/vendor.min.js"), blob("big.py", 999_999)]
        + [{"path": "pkg", "type": "tree"}, blob("README.md"), blob("app.py")]
    )
    seen = _install(monkeypatch, _trees_repo(tree, {"app.py": "import pkg.m00\n", "pkg/m00.py": "def go(): ...\n"}))
    body = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop"}).json()
    paths = [n["path"] for n in body["nodes"]]
    assert body["ingestion"] == "git-trees" and body["ref"] == "main" and body["cached"] is False
    assert len(paths) == 57 and body["truncated"] is False  # V2 cap is 500: nothing is cut here
    assert "app.py" in paths and "pkg/m00.py" in paths  # breadth-first kept every root-level file
    assert not any(p.startswith("node_modules/") or p.endswith(".min.js") or p == "big.py" for p in paths)
    assert all("/contents" not in u for u in seen)  # Trees path never touched the Contents API
    assert any(u.startswith(f"{github_fetcher.RAW_ROOT}/acme/shop/main/") for u in seen)
    assert {"source": "app.py", "target": "pkg/m00.py", "relation": "imports", "symbols": []} in body["edges"]

    small = [blob("a/b/c/d/deep_ok.py"), blob("a/b/c/d/e/too_deep.py")]
    _install(monkeypatch, _trees_repo(small, {}))
    github_fetcher.clear_cache()
    deep = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop"}).json()
    assert [n["path"] for n in deep["nodes"]] == ["a/b/c/d/deep_ok.py"]


def test_trees_failure_falls_back_to_contents(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _trees_repo([], {}, tree_status=500))
    body = client.post("/api/analyze", json={"repo_url": "github.com/acme/shop"}).json()
    assert body["ingestion"] == "contents"
    assert [n["path"] for n in body["nodes"]] == ["only.py"]


def test_empty_repo_and_ref_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _trees_repo([], {}, tree_status=409))
    response = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop"})
    assert response.status_code == 400
    assert response.json()["detail"] == "No supported source files found (.py, .ts, .js). Try the sample project."

    _install(monkeypatch, _trees_repo([{"path": "README.md", "type": "blob", "size": 3}], {}))
    response = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop"})
    assert response.json()["detail"] == "No supported source files found (.py, .ts, .js). Try the sample project."

    _install(monkeypatch, _trees_repo([], {}, tree_status=404))
    response = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop/tree/nope"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Branch or tag 'nope' was not found in acme/shop."

    _install(monkeypatch, lambda request: httpx.Response(403, json={"message": "API rate limit exceeded"}))
    response = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop"})
    assert "rate limit" in response.json()["detail"]


def test_explicit_ref_from_tree_url(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(monkeypatch, _trees_repo([{"path": "x.py", "type": "blob", "size": 4}], {"x.py": "Y = 2\n"}, branch="dev"))
    body = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop/tree/dev/src"}).json()
    assert body["ref"] == "dev"
    assert not any(u.endswith("/repos/acme/shop") for u in seen)  # ref known: no metadata call


def test_repeat_analysis_is_served_from_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(monkeypatch, _trees_repo([{"path": "x.py", "type": "blob", "size": 4}], {"x.py": "Y = 2\n"}))
    first = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop"}).json()
    calls_after_first = len(seen)
    second = client.post("/api/analyze", json={"repo_url": "https://github.com/ACME/Shop.git"}).json()
    assert first["cached"] is False and second["cached"] is True
    assert len(seen) == calls_after_first  # no new GitHub requests
    assert second["nodes"] == first["nodes"]


def test_ttl_cache_expiry_and_lru_eviction() -> None:
    now = [0.0]
    cache: TTLCache[str, int] = TTLCache(maxsize=2, ttl_seconds=10, clock=lambda: now[0])
    cache.set("a", 1)
    cache.set("b", 2)
    assert cache.get("a") == 1
    cache.set("c", 3)  # evicts least-recently-used "b"
    assert cache.get("b") is None and cache.get("a") == 1
    now[0] = 11
    assert cache.get("a") is None and len(cache) == 1


# ---------------------------------------------------------------- answer cache & grounded context


@pytest.fixture
def fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-fake-1234567890")


def test_repeat_question_uses_answer_cache(fake_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []

    async def fake_llm(provider: agent_engine.Provider, system: str, user: str) -> str:
        prompts.append(user)
        return "Changing `backend/auth.py` breaks `backend/routes.py`."

    monkeypatch.setattr(agent_engine, "_call_llm", fake_llm)
    payload = {"question": "What breaks?", "graph": get_sample_graph().model_dump(), "selected_node_id": "backend/auth.py"}
    first = client.post("/api/ask", json=payload).json()
    assert len(prompts) == 3
    assert "verify_jwt (function L" in prompts[0] and "uses: AuthError, require_session" in prompts[0]
    second = client.post("/api/ask", json={**payload, "question": "  what   BREAKS? "}).json()
    assert len(prompts) == 3  # served from cache
    assert second["answer"] == first["answer"]
    assert second["agent_trace"][0].startswith("cache: hit")


def test_failed_answers_are_not_cached(fake_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def flaky(provider: agent_engine.Provider, system: str, user: str) -> str:
        calls["n"] += 1
        raise agent_engine.LLMError("The AI provider timed out.")

    monkeypatch.setattr(agent_engine, "_call_llm", flaky)
    payload = {"question": "Impact?", "graph": get_sample_graph().model_dump()}
    assert client.post("/api/ask", json=payload).json()["error"]
    before = calls["n"]
    client.post("/api/ask", json=payload)
    assert calls["n"] > before


def test_parse_repo_ref_variants() -> None:
    assert github_fetcher.parse_repo_ref("github.com/a/b") == github_fetcher.RepoRef("a", "b", None)
    assert github_fetcher.parse_repo_ref("https://github.com/a/b.git") == github_fetcher.RepoRef("a", "b", None)
    assert github_fetcher.parse_repo_ref("https://github.com/a/b/tree/main/src").ref == "main"
    with pytest.raises(github_fetcher.FetchError):
        github_fetcher.parse_repo_ref("https://gitlab.com/a/b")
    assert asyncio.iscoroutinefunction(github_fetcher.fetch_github_graph)
