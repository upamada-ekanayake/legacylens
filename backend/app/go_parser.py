"""V3: read Go with Tree-sitter and return the same `FileFacts` as the Python/JS scanners.

`analyze_go_parsed` is called by `parser.analyze_file` for every `.go` file. Facts come only from
Tree-sitter nodes, never from guesses.

Honest limitations (also documented in the tests):

* **No rename detection.** A symbol that disappears is only reported by `/api/compare` as removed.
* **Export detection uses the uppercase rule.** Go exports a name when it starts with an uppercase
  letter. That is correct for library packages, but names in `package main` are also "exported" by
  this rule even though nothing imports them.
* **Routes are framework patterns.** `r.GET("/users", h)` and friends are recognised on any receiver
  with a method named GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS/Any, plus `Handle`/`HandleFunc` with a
  literal pattern. Custom routers, `Group` prefixes and constants as paths are not resolved.
* **Imports are package paths, not files.** Go files in one package never import each other, so
  `go_imports` is reported but it does not create file edges.
"""

from __future__ import annotations

import re
from typing import Iterator, Optional

from tree_sitter import Language, Node, Parser

import tree_sitter_go

from .parser import FileFacts, Route, _SymbolTable, line_count

_LANGUAGE: Optional[Language] = None
_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "ANY"}
_HANDLE_METHODS = {"Handle", "HandleFunc"}
_ROUTE_METHOD_LIMIT = 50
_GO_SUMMARY_SKIP = ("copyright", "license", "spdx", "all rights reserved", "+build", "//go:build")


def _language() -> Language:
    global _LANGUAGE
    if _LANGUAGE is None:
        _LANGUAGE = Language(tree_sitter_go.language())
    return _LANGUAGE


def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _unquote(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"`":
        return raw[1:-1]
    return raw


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        stack.extend(reversed(current.named_children))
        yield current


def _is_exported(name: str) -> bool:
    return bool(name) and name[0].isupper()


# --------------------------------------------------------------------------- imports


def _collect_import(source: bytes, facts: FileFacts, node: Node) -> None:
    """`import "fmt"` and the grouped form both end in one or more `import_spec` nodes."""
    for spec in _walk(node):
        if spec.type != "import_spec":
            continue
        path_node = spec.child_by_field_name("path")
        if path_node is None:
            continue
        path = _unquote(_text(source, path_node)).strip()
        if path and path not in facts.go_imports:
            facts.go_imports.append(path)


def package_name(path: str) -> str:
    """`"github.com/gin-gonic/gin"` -> `gin`; `"net/http"` -> `http`."""
    return path.rstrip("/").rsplit("/", 1)[-1]


def is_standard_library(path: str) -> bool:
    """A Go standard library path has no dot in its first segment (`fmt`, `net/http`)."""
    return "." not in path.split("/", 1)[0]


# --------------------------------------------------------------------------- declarations


def _const_or_var_names(source: bytes, spec: Node) -> list[str]:
    names: list[str] = []
    name_node = spec.child_by_field_name("name")
    if name_node is not None and name_node.type == "identifier":
        names.append(_text(source, name_node))
    for child in spec.named_children:
        if child.type == "identifier":
            text = _text(source, child)
            if text not in names:
                names.append(text)
    return names


def _declare_type(table: _SymbolTable, source: bytes, spec: Node) -> None:
    name_node = spec.child_by_field_name("name")
    if name_node is None:
        return
    name = _text(source, name_node)
    type_node = spec.child_by_field_name("type")
    if type_node is not None and type_node.type == "interface_type":
        kind = "interface"
    elif type_node is not None and type_node.type == "struct_type":
        kind = "class"
    else:
        kind = "type"
    table.add(name, kind, _line(spec), _is_exported(name))


# --------------------------------------------------------------------------- calls


def _callee(source: bytes, call: Node) -> Optional[str]:
    """`Println` for `fmt.Println()`, `Handle` for `Handle()`, `f` for `f()()`."""
    function = call.child_by_field_name("function")
    if function is None:
        return None
    if function.type == "selector_expression":
        field = function.child_by_field_name("field")
        if field is None:
            return None
        return _text(source, field)[:120] or None
    if function.type in ("identifier", "field_identifier"):
        return _text(source, function)[:120] or None
    return None


def _defined_functions(source: bytes, root: Node) -> list[tuple[str, Optional[Node]]]:
    found: list[tuple[str, Optional[Node]]] = []
    for node in _walk(root):
        if node.type in ("function_declaration", "method_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                continue
            found.append((_text(source, name_node), node.child_by_field_name("body")))
    return found


def _function_calls(source: bytes, root: Node) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {}
    for name, body in _defined_functions(source, root):
        if body is None:
            continue
        seen: list[str] = []
        for node in _walk(body):
            if node.type == "call_expression":
                callee = _callee(source, node)
                if callee and callee not in seen:
                    seen.append(callee)
        previous = calls.get(name, [])
        calls[name] = previous + [c for c in seen if c not in previous]
    return {name: sorted(values) for name, values in sorted(calls.items())}


# --------------------------------------------------------------------------- routes


def _route(source: bytes, facts: FileFacts, call: Node) -> None:
    function = call.child_by_field_name("function")
    if function is None or function.type != "selector_expression":
        return
    field = function.child_by_field_name("field")
    if field is None:
        return
    method = _text(source, field)
    if method not in _HTTP_METHODS and method not in _HANDLE_METHODS:
        return
    args = call.child_by_field_name("arguments")
    if args is None or not args.named_children:
        return
    first = args.named_children[0]
    if first.type != "interpreted_string_literal":
        return
    raw = _unquote(_text(source, first))
    if not raw.startswith("/"):
        return
    if len(facts.routes) >= _ROUTE_METHOD_LIMIT:
        return
    facts.routes.append(
        Route(method="ANY" if method in _HANDLE_METHODS else method.upper(), path=raw, line=_line(call))
    )


# --------------------------------------------------------------------------- summary


def _go_summary(text: str) -> str:
    """The first comment line above `package`, minus licence and build-tag noise."""
    lines: list[str] = []
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if line.startswith("package "):
            break
        if not line.startswith("//"):
            continue
        body = line.lstrip("/").strip()
        lower = body.lower()
        if not body or any(marker in lower for marker in _GO_SUMMARY_SKIP):
            continue
        lines.append(body)
        if len(body) >= 40:
            break
    summary = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return summary[:160]


# --------------------------------------------------------------------------- entry point


def analyze_go_parsed(path: str, source: str) -> FileFacts:
    """Same `FileFacts` shape as `parser.analyze_python` / `treesitter_probe.analyze_js_ts_parsed`."""
    text = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language="go", lines=line_count(text))
    facts.summary = _go_summary(text)

    parser = Parser(_language())
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node
    if root.has_error:
        facts.parse_error = "Go source has syntax errors; facts may be incomplete."

    table = _SymbolTable()
    for node in _walk(root):
        kind = node.type
        if kind == "import_declaration":
            _collect_import(source_bytes, facts, node)
        elif kind == "function_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source_bytes, name_node)
                table.add(name, "function", _line(node), _is_exported(name))
        elif kind == "method_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source_bytes, name_node)
                table.add(name, "function", _line(node), _is_exported(name))
        elif kind == "type_spec":
            _declare_type(table, source_bytes, node)
        elif kind == "const_spec":
            for name in _const_or_var_names(source_bytes, node):
                table.add(name, "constant", _line(node), _is_exported(name))
        elif kind == "var_spec":
            for name in _const_or_var_names(source_bytes, node):
                table.add(name, "variable", _line(node), _is_exported(name))
        elif kind == "call_expression":
            _route(source_bytes, facts, node)

    for route in facts.routes:
        table.add(route.label, "route", route.line, True)

    facts.symbols = table.sorted()
    facts.function_calls = _function_calls(source_bytes, root)
    return facts
