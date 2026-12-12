"""Regression tests for issues found in the pre-deployment audit."""

from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app import github_fetcher
from app.agent_engine import extract_references
from app.cache import env_seconds
from app.main import app
from app.models import CodeNode, GraphPayload
from app.parser import build_graph, line_count
from app.sample_data import get_sample_graph

client = TestClient(app)
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _node(nodes: list[CodeNode], node_id: str) -> CodeNode:
    return next(n for n in nodes if n.id == node_id)


# ---------------------------------------------------------------- grounding / parser


def test_citations_match_whole_paths_only() -> None:
    nodes, edges, cycles = build_graph({"a.py": "X = 1\n", "data.py": "Y = 2\n", "src/api.py": "Z = 3\n", "api.py": "W = 4\n"})
    graph = GraphPayload(source_type="github", repo_name="t/t", nodes=nodes, edges=edges, cycles=cycles)
    assert extract_references("Open `data.py`, then `src/api.py`.", graph) == ["data.py", "src/api.py"]
    assert extract_references("Edit `api.py` and a.py.", graph) == ["api.py", "a.py"]


def test_stdlib_names_never_suffix_match_repo_files() -> None:
    _, edges, _ = build_graph(
        {
            "utils/json.py": "def dumps(): ...\n",
            "main.py": "import json\nfrom types import SimpleNamespace\n",
            "lib/types.py": "class SimpleNamespace: ...\n",
            "tool.py": "from utils import json\n",
            "src/pkg/models.py": "class M: ...\n",
            "app.py": "from pkg.models import M\n",
        }
    )
    pairs = {(e.source, e.target) for e in edges}
    assert ("main.py", "utils/json.py") not in pairs and ("main.py", "lib/types.py") not in pairs
    assert ("tool.py", "utils/json.py") in pairs  # explicit package import still resolves
    assert ("app.py", "src/pkg/models.py") in pairs  # src/ layout suffix match still works


def test_unparsable_python_is_reported_not_silently_empty() -> None:
    nodes, _, _ = build_graph({"legacy.py": "print 'hello'\n", "deep.py": "x = " + "[" * 300 + "]" * 300 + "\n"})
    assert _node(nodes, "legacy.py").parse_error.startswith("SyntaxError at line 1")
    assert _node(nodes, "deep.py").parse_error  # too deeply nested: reported, no 500
    assert _node(nodes, "legacy.py").symbols == []


def test_bom_and_line_endings() -> None:
    nodes, edges, _ = build_graph({"a.py": "\ufeffimport b\nX = 1\n", "b.py": "Y = 1\r\nZ = 2\r\n"})
    assert [(e.source, e.target) for e in edges] == [("a.py", "b.py")]
    assert _node(nodes, "a.py").symbols[0].line == 2
    assert line_count("a\x0cb\nc\u2028d\n") == 2  # form feed / U+2028 are not line breaks for ast
    assert line_count("a\rb\r\nc") == 3 and line_count("") == 0


def test_route_without_methods_defaults_to_get() -> None:
    server = "from flask import Flask\napp = Flask(__name__)\n@app.route('/api/items')\ndef items(): ...\n"
    _, edges, _ = build_graph({"server.py": server, "post.ts": "fetch('/api/items', { method: 'POST' });\n"})
    assert edges == []  # a POST client must not link to a GET-only route
    _, edges, _ = build_graph({"server.py": server, "get.ts": "fetch('/api/items');\n"})
    assert [(e.source, e.symbols) for e in edges] == [("get.ts", ["GET /api/items"])]


def test_mjs_and_cjs_are_supported() -> None:
    nodes, edges, _ = build_graph({"cli.mjs": "import { run } from './lib.cjs';\n", "lib.cjs": "exports.run = () => 1;\n"})
    assert {n.language for n in nodes} == {"javascript"}
    assert [(e.source, e.target, e.symbols) for e in edges] == [("cli.mjs", "lib.cjs", ["run"])]


# ---------------------------------------------------------------- ingestion


def _install(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> list[str]:
    seen: list[str] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)

    transport = httpx.MockTransport(recording)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(github_fetcher.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(transport=transport, **kw))
    return seen


def test_slashed_branch_names_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/git/trees/feature%2Fx?" in url:
            return httpx.Response(200, json={"tree": [{"path": "a.py", "type": "blob", "size": 3}]})
        if "/git/trees/" in url:
            return httpx.Response(404, json={})
        if url.startswith(github_fetcher.RAW_ROOT):
            assert "/feature/x/a.py" in url
            return httpx.Response(200, text="X = 1\n")
        return httpx.Response(404, json={})

    _install(monkeypatch, handler)
    body = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/shop/tree/feature/x/src"}).json()
    assert body["ref"] == "feature/x" and [n["path"] for n in body["nodes"]] == ["a.py"]


def test_dot_segments_rejected() -> None:
    for url in ("https://github.com/../shop", "https://github.com/acme/..", "https://github.com/acme/shop/tree/../x"):
        with pytest.raises(github_fetcher.FetchError):
            github_fetcher.parse_repo_ref(url)
    assert github_fetcher.parse_repo_ref("https://github.com/acme/shop/issues/5") == github_fetcher.RepoRef("acme", "shop")


def test_only_skipped_files_gives_honest_message(monkeypatch: pytest.MonkeyPatch) -> None:
    tree = [{"path": "a/b/c/d/e/deep.py", "type": "blob", "size": 10}, {"path": "vendor/x.js", "type": "blob", "size": 10}]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/git/trees/" in url:
            return httpx.Response(200, json={"tree": tree})
        return httpx.Response(200, json={"default_branch": "main"})

    _install(monkeypatch, handler)
    detail = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/deep"}).json()["detail"]
    assert detail.startswith("No analyzable source files found: 2 .py/.ts/.js files were skipped")


def test_contents_fallback_with_bad_json_is_a_400(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/git/trees/" in url:
            return httpx.Response(500)
        if "/contents" in url:
            return httpx.Response(200, text="<html>oops</html>")
        return httpx.Response(200, json={"default_branch": "main"})

    _install(monkeypatch, handler)
    response = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/broken"})
    assert response.status_code == 400 and "unexpected response" in response.json()["detail"]


def test_unparsable_files_surface_as_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/git/trees/" in url:
            return httpx.Response(200, json={"tree": [{"path": "old.py", "type": "blob", "size": 20}, {"path": "new.py", "type": "blob", "size": 5}]})
        if url.endswith("/old.py"):
            return httpx.Response(200, text="print 'py2'\n")
        if url.endswith("/new.py"):
            return httpx.Response(200, text="X = 1\n")
        return httpx.Response(200, json={"default_branch": "main"})

    _install(monkeypatch, handler)
    body = client.post("/api/analyze", json={"repo_url": "https://github.com/acme/legacy"}).json()
    assert body["warnings"] == ["1 file could not be parsed and show no symbols or imports (e.g. old.py: SyntaxError at line 1: Missing parentheses in call to 'print'. Did you mean print(...)?)."]


# ---------------------------------------------------------------- config & limits


def test_env_seconds_tolerates_bad_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LL_TEST_TTL", "abc")
    assert env_seconds("LL_TEST_TTL", 300) == 300
    monkeypatch.setenv("LL_TEST_TTL", "-5")
    assert env_seconds("LL_TEST_TTL", 300) == 300
    monkeypatch.setenv("LL_TEST_TTL", "42")
    assert env_seconds("LL_TEST_TTL", 300) == 42


def test_oversized_posted_graphs_are_rejected() -> None:
    from app.models import MAX_POSTED_EDGES, MAX_POSTED_NODES

    edge = {"source": "a", "target": "b"}
    assert client.post("/api/impact", json={"target_id": "a", "edges": [edge] * (MAX_POSTED_EDGES + 1)}).status_code == 422
    graph = get_sample_graph().model_dump()
    copies = MAX_POSTED_NODES // len(graph["nodes"]) + 1
    graph["nodes"] = graph["nodes"] * copies  # one node over the V2 limit
    assert client.post("/api/ask", json={"question": "x", "graph": graph}).status_code == 422


def test_importing_a_submodule_does_not_depend_on_the_package_init() -> None:
    # `from . import sessions` depends on pkg/sessions.py only. It used to add a symbol-less edge to
    # pkg/__init__.py as well, which invented loops (psf/requests showed 11 files in a cycle, not 8).
    _, edges, cycles = build_graph(
        {
            "pkg/__init__.py": "__version__ = '1'\nfrom .api import get\n",
            "pkg/api.py": "from . import sessions\nfrom . import __version__\n\ndef get():\n    return sessions.send()\n",
            "pkg/sessions.py": "def send():\n    return 1\n",
            "pkg/models.py": "from . import sessions\n",
            "pkg/everything.py": "from . import *\n",
            "app.py": "import pkg\nfrom pkg import sessions, api\n",
        }
    )
    pairs = {(e.source, e.target): e.symbols for e in edges}
    assert ("pkg/models.py", "pkg/sessions.py") in pairs and ("pkg/models.py", "pkg/__init__.py") not in pairs
    assert ("pkg/api.py", "pkg/__init__.py") in pairs  # `__version__` really comes from the package, so this edge stays
    assert ("pkg/everything.py", "pkg/__init__.py") in pairs  # a star import can pull anything from it
    assert ("app.py", "pkg/__init__.py") in pairs  # `import pkg` loads the package
    assert {("app.py", "pkg/sessions.py"), ("app.py", "pkg/api.py")} <= set(pairs)
    assert [c.nodes for c in cycles] == [["pkg/__init__.py", "pkg/api.py"]]  # only the real loop (via __version__)
