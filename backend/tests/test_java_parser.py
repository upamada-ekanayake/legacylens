"""V3 Java support: real-file parse, caller map, Spring routes, wildcard imports, dispatch.

Known limits (documented in app/java_parser.py, not tested here): no rename detection; wildcards are
stored but not resolved; only Spring `@*Mapping` annotations are read; class-level route prefixes are
not joined; imports are class paths, so they make no file edges.
"""

from pathlib import Path

from app.java_parser import analyze_java_parsed
from app.parser import analyze_file, build_graph, is_supported, is_test_path

FIXTURE = Path(__file__).parent / "fixtures" / "java" / "OwnerController.java"

CONTROLLER = """package com.example.api;

import java.util.List;
import java.util.*;
import static java.util.Objects.requireNonNull;

@RestController
@RequestMapping("/api")
public class ItemController {
    private final Store store = new Store();
    public static final int LIMIT = 10;

    public ItemController(Store store) {
        this.store = requireNonNull(store);
    }

    @GetMapping("/users")
    public List<String> users() {
        System.out.println("ok");
        return store.all();
    }

    @PostMapping("/items/{id}")
    public void create(String id) {
        helper(id);
    }

    @PutMapping(value = "/items/{id}")
    public void update(String id) {
        store.save(id);
    }

    public void doWork() {
        System.out.println("ok");
    }

    private void helper(String id) {
        store.save(id);
    }
}
"""


def _real():
    return analyze_java_parsed(
        "src/main/java/org/springframework/samples/petclinic/owner/OwnerController.java",
        FIXTURE.read_text(encoding="utf-8"),
    )


def test_real_spring_file_yields_imports_exports_calls_and_routes() -> None:
    """Gate 1: a real Spring PetClinic controller parses into imports, symbols, calls and routes."""
    facts = _real()
    assert facts.language == "java"
    assert facts.parse_error is None

    assert "java.util.List" in facts.java_imports
    assert "org.springframework.web.bind.annotation.GetMapping" in facts.java_imports
    assert "org.springframework.web.bind.annotation.PostMapping" in facts.java_imports

    symbols = {s.name: s for s in facts.symbols}
    assert symbols["OwnerController"].kind == "class"
    assert symbols["OwnerController"].exported is False  # the real class is package-private
    assert symbols["initCreationForm"].exported is True
    assert symbols["addPaginationModel"].exported is False
    assert symbols["VIEWS_OWNER_CREATE_OR_UPDATE_FORM"].kind == "constant"

    assert "findByLastNameStartingWith" in facts.function_calls["findPaginatedForOwnersLastName"]
    assert "findById" in facts.function_calls["findOwner"]

    routes = {(r.method, r.path) for r in facts.routes}
    assert {("GET", "/owners/new"), ("POST", "/owners/new"), ("GET", "/owners/find")} <= routes


def test_caller_map_for_do_work() -> None:
    """Gate 2: `System.out.println(...)` is recorded as the callee `println`."""
    facts = analyze_java_parsed("ItemController.java", CONTROLLER)
    assert facts.function_calls["doWork"] == ["println"]
    assert facts.function_calls["create"] == ["helper"]
    assert facts.function_calls["users"] == ["all", "println"]
    assert facts.function_calls["helper"] == ["save"]


def test_spring_routes_and_class_prefix_simplification() -> None:
    """Gate 3: method-level paths are read; the class-level `/api` prefix is not joined."""
    facts = analyze_java_parsed("ItemController.java", CONTROLLER)
    routes = {(r.method, r.path) for r in facts.routes}
    assert routes == {
        ("GET", "/users"),
        ("POST", "/items/{id}"),
        ("PUT", "/items/{id}"),
    }
    assert ("ANY", "/api") not in routes
    labels = {s.name for s in facts.symbols}
    assert "GET /users" in labels and "POST /items/{id}" in labels


def test_wildcard_and_static_imports_are_captured() -> None:
    """Gate 5: `import java.util.*;` is stored as written and does not crash the parser."""
    facts = analyze_java_parsed("ItemController.java", CONTROLLER)
    assert facts.java_imports == [
        "java.util.List",
        "java.util.*",
        "java.util.Objects.requireNonNull",
    ]


def test_symbols_and_export_rule() -> None:
    facts = analyze_java_parsed("ItemController.java", CONTROLLER)
    symbols = {s.name: s for s in facts.symbols}
    assert (symbols["ItemController"].kind, symbols["ItemController"].exported) == ("class", True)
    assert (symbols["LIMIT"].kind, symbols["LIMIT"].exported) == ("constant", True)
    assert symbols["store"].kind == "variable"
    assert symbols["store"].exported is False
    assert symbols["helper"].exported is False
    assert symbols["doWork"].kind == "function"


def test_annotations_without_a_path_are_ignored() -> None:
    source = """package demo;
public class C {
    @RequestMapping(method = RequestMethod.GET)
    public void home() {}
}
"""
    facts = analyze_java_parsed("C.java", source)
    assert facts.routes == []


def test_analyze_file_dispatches_java_and_graph_keeps_class_paths() -> None:
    assert is_supported("src/Main.java") is True
    assert is_test_path("src/test/java/FooTest.java") is True
    facts = analyze_file("src/ItemController.java", CONTROLLER)
    assert facts.language == "java" and facts.symbols and facts.function_calls

    nodes, edges, _ = build_graph({"src/ItemController.java": CONTROLLER})
    assert nodes[0].language == "java"
    assert nodes[0].external_imports == ["java.util.List", "java.util.*", "java.util.Objects.requireNonNull"]
    # No file edge is invented from a Java import.
    assert [e for e in edges if "#" not in e.source and "#" not in e.target] == []


def test_syntax_error_is_reported_not_raised() -> None:
    facts = analyze_java_parsed("Broken.java", "public class Broken {\n    void x( {\n")
    assert facts.parse_error is not None and "syntax errors" in facts.parse_error


def test_empty_java_file_is_safe() -> None:
    facts = analyze_java_parsed("Empty.java", "")
    assert facts.symbols == [] and facts.java_imports == [] and facts.function_calls == {}
