"""V3 Go support: real-file parse, export rule, caller map, grouped imports, routes, dispatch.

Known limits (documented in app/go_parser.py, not tested here): no rename detection; exports use the
uppercase rule, so `package main` names also look exported; routes are framework patterns only.
"""

from pathlib import Path

from app.go_parser import analyze_go_parsed, is_standard_library, package_name
from app.parser import analyze_file, build_graph, is_supported, is_test_path

FIXTURE = Path(__file__).parent / "fixtures" / "go" / "gin_auth.go"

GROUPED = """package demo

import (
\t"fmt"
\t"net/http"
\t"github.com/gin-gonic/gin"
)

const MaxUsers = 10

type Store struct {
\tName string
}

type Reader interface {
\tRead() error
}

func HandleRequest() {
\tfmt.Println("ok")
\thttp.Error(nil, "x", 500)
}

func main() {
\tHandleRequest()
}

func (s Store) Greet() string {
\treturn s.Name
}

func setup(r *gin.Engine) {
\tr.GET("/users", HandleRequest)
\tr.POST("/users", HandleRequest)
\tr.HandleFunc("/health", HandleRequest)
\tr.DELETE("/users/:id", HandleRequest)
\thttp.Get("https://example.com/")
}
"""


def _real():
    return analyze_go_parsed("gin/auth.go", FIXTURE.read_text(encoding="utf-8"))


def test_real_gin_file_yields_imports_exports_and_calls() -> None:
    """Gate 1: a real public Go file parses into imports, exported functions and calls."""
    facts = _real()
    assert facts.language == "go"
    assert facts.parse_error is None
    assert "net/http" in facts.go_imports
    assert "crypto/subtle" in facts.go_imports
    assert "github.com/gin-gonic/gin/internal/bytesconv" in facts.go_imports

    symbols = {s.name: s for s in facts.symbols}
    assert symbols["BasicAuth"].exported is True
    assert symbols["BasicAuth"].kind == "function"
    assert symbols["BasicAuthForRealm"].exported is True
    assert symbols["processAccounts"].exported is False
    assert symbols["AuthUserKey"].kind == "constant"
    assert symbols["AuthUserKey"].exported is True
    assert "Quote" in facts.function_calls["BasicAuthForRealm"]
    assert "ConstantTimeCompare" in facts.function_calls["searchCredential"]


def test_caller_map_and_lowercase_functions() -> None:
    """Gate 2: `HandleRequest` calls `fmt.Println`, so the callee is `Println`."""
    facts = analyze_go_parsed("demo/main.go", GROUPED)
    assert facts.function_calls["HandleRequest"] == ["Error", "Println"]
    assert facts.function_calls["main"] == ["HandleRequest"]
    assert facts.function_calls["setup"] == ["DELETE", "GET", "Get", "HandleFunc", "POST"]
    assert facts.function_calls["Greet"] == []
    assert {s.name: s.exported for s in facts.symbols}["main"] is False


def test_grouped_imports_are_all_captured() -> None:
    """Gate 5: one import_declaration with import_spec_list keeps all three paths."""
    facts = analyze_go_parsed("demo/main.go", GROUPED)
    assert facts.go_imports == ["fmt", "net/http", "github.com/gin-gonic/gin"]
    assert package_name("github.com/gin-gonic/gin") == "gin"
    assert package_name("net/http") == "http"
    assert is_standard_library("net/http") is True
    assert is_standard_library("fmt") is True
    assert is_standard_library("github.com/gin-gonic/gin") is False


def test_type_kinds_and_export_rule() -> None:
    facts = analyze_go_parsed("demo/main.go", GROUPED)
    symbols = {s.name: s for s in facts.symbols}
    assert (symbols["Store"].kind, symbols["Store"].exported) == ("class", True)
    assert (symbols["Reader"].kind, symbols["Reader"].exported) == ("interface", True)
    assert (symbols["MaxUsers"].kind, symbols["MaxUsers"].exported) == ("constant", True)
    assert symbols["Greet"].kind == "function" and symbols["Greet"].exported is True


def test_routes_from_gin_style_calls() -> None:
    """Gate 3: route paths are read from the first string argument; URLs are not routes."""
    facts = analyze_go_parsed("demo/main.go", GROUPED)
    routes = {(r.method, r.path) for r in facts.routes}
    assert routes == {
        ("GET", "/users"),
        ("POST", "/users"),
        ("DELETE", "/users/:id"),
        ("ANY", "/health"),
    }
    labels = {s.name for s in facts.symbols}
    assert "GET /users" in labels and "ANY /health" in labels


def test_analyze_file_dispatches_go_and_graph_keeps_package_imports() -> None:
    assert is_supported("cmd/server/main.go") is True
    assert is_test_path("pkg/auth_test.go") is True
    source = GROUPED
    facts = analyze_file("cmd/server/main.go", source)
    assert facts.language == "go" and facts.symbols and facts.function_calls

    nodes, edges, _ = build_graph({"cmd/server/main.go": source})
    node = nodes[0]
    assert node.language == "go"
    assert node.external_imports == ["fmt", "net/http", "github.com/gin-gonic/gin"]
    # Go imports are packages, not files: no edge joins this file to another file.
    assert [e for e in edges if "#" not in e.source and "#" not in e.target] == []
    # The function subgraph still records that main() calls HandleRequest().
    assert any(e.relation == "calls" and e.source.endswith("#main") for e in edges)


def test_syntax_error_is_reported_not_raised() -> None:
    facts = analyze_go_parsed("broken.go", "package main\n\nfunc {\n\tx :=\n")
    assert facts.parse_error is not None and "syntax errors" in facts.parse_error
    assert facts.symbols == []


def test_empty_go_file_is_safe() -> None:
    facts = analyze_go_parsed("empty.go", "")
    assert facts.symbols == [] and facts.go_imports == [] and facts.function_calls == {}
