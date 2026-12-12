"""V3: read C# with Tree-sitter and return the same `FileFacts` as the Python/JS/Go/Java scanners.

`analyze_csharp_parsed` is called by `parser.analyze_file` for every `.cs` file. Facts come only from
Tree-sitter nodes, never from guesses.

Honest limitations (also documented in the tests):

* **No rename detection.** A symbol that disappears is only reported by `/api/compare` as removed.
* **Routes are ASP.NET Core attribute patterns.** Only `[HttpGet]`, `[HttpPost]`, `[HttpPut]`,
  `[HttpDelete]`, `[HttpPatch]` and `[Route]` are read. Minimal APIs (`app.MapGet`), older ASP.NET MVC
  routes and custom attributes are missed.
* **Class-level route prefixes are not joined.** With `[Route("api/[controller]")]` on the class and
  `[HttpGet("users")]` on a method, only `users` is recorded.
* **Imports are namespaces, not files.** A `using` directive names a namespace, so `cs_imports` is
  reported but it does not create file edges.
* **Exports use the `public` modifier.** `protected` and `internal` members are not exported here.
* **A constructor shares its class's name.** It is kept as a `function` in `function_calls` but never
  raises the export flag of the class, so a public constructor cannot mark an internal class as
  exported.
"""

from __future__ import annotations

import re
from typing import Iterator, Optional

from tree_sitter import Language, Node, Parser

import tree_sitter_c_sharp

from .parser import FileFacts, Route, _SymbolTable, line_count

_LANGUAGE: Optional[Language] = None
_ROUTE_ATTRIBUTES = {
    "HttpGet": "GET",
    "HttpPost": "POST",
    "HttpPut": "PUT",
    "HttpDelete": "DELETE",
    "HttpPatch": "PATCH",
    "Route": "ANY",
}
_TYPE_KINDS = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "struct_declaration": "class",
    "record_declaration": "class",
}
_USING_TYPES = ("using_directive", "global_using_directive")


def _language() -> Language:
    global _LANGUAGE
    if _LANGUAGE is None:
        _LANGUAGE = Language(tree_sitter_c_sharp.language())
    return _LANGUAGE


def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _unquote(raw: str) -> str:
    if raw.startswith('@"') and raw.endswith('"'):
        return raw[2:-1]
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"`":
        return raw[1:-1]
    return raw


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        stack.extend(reversed(current.named_children))
        yield current


def _has_word(source: bytes, node: Node, word: str) -> bool:
    """C# has no `modifiers` node: `public`, `internal`, `const` are plain children."""
    return any(_text(source, child) == word for child in node.children)


def _is_public(source: bytes, node: Node) -> bool:
    return _has_word(source, node, "public")


# --------------------------------------------------------------------------- imports


def _collect_using(source: bytes, facts: FileFacts, node: Node) -> None:
    scope = next((c for c in node.named_children if c.type == "qualified_name"), None)
    if scope is None:
        scope = next((c for c in node.named_children if c.type == "identifier"), None)
    if scope is None:
        return
    path = _text(source, scope).replace(" ", "")
    if path and path not in facts.cs_imports:
        facts.cs_imports.append(path)


# --------------------------------------------------------------------------- declarations


def _declare_fields(source: bytes, table: _SymbolTable, node: Node) -> None:
    exported = _is_public(source, node)
    constant = _has_word(source, node, "const")
    for declaration in (c for c in node.named_children if c.type == "variable_declaration"):
        for declarator in (c for c in declaration.named_children if c.type == "variable_declarator"):
            name_node = declarator.child_by_field_name("name")
            if name_node is None:
                continue
            table.add(_text(source, name_node), "constant" if constant else "variable", _line(declarator), exported)


# --------------------------------------------------------------------------- calls


def _callee(source: bytes, call: Node) -> Optional[str]:
    function = call.child_by_field_name("function")
    if function is None:
        return None
    if function.type == "member_access_expression":
        name_node = function.child_by_field_name("name")
        return (_text(source, name_node)[:120] or None) if name_node is not None else None
    if function.type in ("identifier", "generic_name"):
        return _text(source, function)[:120] or None
    return None


def _defined_methods(source: bytes, root: Node) -> list[tuple[str, Optional[Node]]]:
    found: list[tuple[str, Optional[Node]]] = []
    for node in _walk(root):
        if node.type in ("method_declaration", "constructor_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                continue
            found.append((_text(source, name_node), node.child_by_field_name("body")))
    return found


def _function_calls(source: bytes, root: Node) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {}
    for name, body in _defined_methods(source, root):
        if body is None:
            continue
        seen: list[str] = []
        for node in _walk(body):
            if node.type == "invocation_expression":
                callee = _callee(source, node)
                if callee and callee not in seen:
                    seen.append(callee)
        previous = calls.get(name, [])
        calls[name] = previous + [c for c in seen if c not in previous]
    return {name: sorted(values) for name, values in sorted(calls.items())}


# --------------------------------------------------------------------------- routes


def _first_string(source: bytes, node: Node) -> Optional[str]:
    for inner in _walk(node):
        if inner.type == "string_literal":
            return _unquote(_text(source, inner))
    return None


def _collect_routes(source: bytes, facts: FileFacts, declaration: Node) -> None:
    """ASP.NET Core attributes sit in `attribute_list` children of the declaration."""
    for attribute_list in (c for c in declaration.named_children if c.type == "attribute_list"):
        for attribute in (c for c in attribute_list.named_children if c.type == "attribute"):
            name_node = attribute.child_by_field_name("name")
            if name_node is None:
                continue
            simple = _text(source, name_node).rsplit(".", 1)[-1]
            method = _ROUTE_ATTRIBUTES.get(simple)
            if method is None:
                continue
            arguments = next((c for c in attribute.named_children if c.type == "attribute_argument_list"), None)
            path = _first_string(source, arguments) if arguments is not None else None
            if not path:
                continue
            facts.routes.append(Route(method=method, path=path, line=_line(attribute)))


# --------------------------------------------------------------------------- summary


def _csharp_summary(text: str) -> str:
    """Text of the first `/// <summary>` block above a declaration."""
    lines: list[str] = []
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if line.startswith("///"):
            body = re.sub(r"</?summary>", "", line[3:]).strip()
            if body.startswith("<") or body.startswith("//"):
                continue
            if body:
                lines.append(body)
            continue
        if lines and not line.startswith(("[", "#")):
            break
    summary = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return summary[:160]


# --------------------------------------------------------------------------- entry point


def analyze_csharp_parsed(path: str, source: str) -> FileFacts:
    """Same `FileFacts` shape as the Python, JS/TS, Go and Java parsers."""
    text = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language="csharp", lines=line_count(text))
    facts.summary = _csharp_summary(text)

    parser = Parser(_language())
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node
    if root.has_error:
        facts.parse_error = "C# source has syntax errors; facts may be incomplete."

    table = _SymbolTable()
    for node in _walk(root):
        kind = node.type
        if kind in _USING_TYPES:
            _collect_using(source_bytes, facts, node)
        elif kind in _TYPE_KINDS:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source_bytes, name_node)
                table.add(name, _TYPE_KINDS[kind], _line(node), _is_public(source_bytes, node))
        elif kind in ("method_declaration", "constructor_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source_bytes, name_node)
                # A constructor has the class's name: the type declaration owns the export flag.
                exported = kind == "method_declaration" and _is_public(source_bytes, node)
                table.add(name, "function", _line(node), exported)
            if kind == "method_declaration":
                _collect_routes(source_bytes, facts, node)
        elif kind == "property_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                table.add(_text(source_bytes, name_node), "variable", _line(node), _is_public(source_bytes, node))
        elif kind == "field_declaration":
            _declare_fields(source_bytes, table, node)

    for route in facts.routes:
        table.add(route.label, "route", route.line, True)

    facts.symbols = table.sorted()
    facts.function_calls = _function_calls(source_bytes, root)
    return facts
