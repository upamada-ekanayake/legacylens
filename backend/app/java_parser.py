"""V3: read Java with Tree-sitter and return the same `FileFacts` as the Python/JS/Go scanners.

`analyze_java_parsed` is called by `parser.analyze_file` for every `.java` file. Facts come only from
Tree-sitter nodes, never from guesses.

Honest limitations (also documented in the tests):

* **No rename detection.** A symbol that disappears is only reported by `/api/compare` as removed.
* **Wildcard imports are not resolved.** `java.util.*` is stored as written; the classes it brings in
  are not inferred, so no file edge is made from it.
* **Routes are Spring-specific.** Only `@GetMapping`, `@PostMapping`, `@PutMapping`, `@DeleteMapping`,
  `@PatchMapping` and `@RequestMapping` are read. JAX-RS (`@Path`), Play and custom servlet mappings
  are missed.
* **Class-level route prefixes are not joined.** With `@RequestMapping("/api")` on the class and
  `@GetMapping("/users")` on a method, only `/users` is recorded.
* **Imports are class paths, not files.** `java.util.List` names a type, and a Java package is a
  directory, so `java_imports` is reported but it does not create file edges.
* **Exports use the `public` modifier.** A public method of a package-private class is marked exported
  even though nothing outside the package can reach it.
* **A constructor shares its class's name.** It is kept as a `function` in `function_calls` but never
  raises the export flag of the class, so a public constructor cannot mark a package-private class
  as exported.
"""

from __future__ import annotations

import re
from typing import Iterator, Optional

from tree_sitter import Language, Node, Parser

import tree_sitter_java

from .parser import FileFacts, Route, _SymbolTable, line_count

_LANGUAGE: Optional[Language] = None
_ROUTE_ANNOTATIONS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
    "RequestMapping": "ANY",
}
_TYPE_KINDS = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "class",
}
_JAVA_SUMMARY_SKIP = ("copyright", "license", "spdx", "all rights reserved", "@author", "licensed under")


def _language() -> Language:
    global _LANGUAGE
    if _LANGUAGE is None:
        _LANGUAGE = Language(tree_sitter_java.language())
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


def _modifiers(node: Node) -> Optional[Node]:
    return next((c for c in node.named_children if c.type == "modifiers"), None)


def _has_word(source: bytes, node: Node, word: str) -> bool:
    modifiers = _modifiers(node)
    if modifiers is None:
        return False
    return any(_text(source, child) == word for child in modifiers.children)


def _is_public(source: bytes, node: Node) -> bool:
    return _has_word(source, node, "public")


# --------------------------------------------------------------------------- imports


def _collect_import(source: bytes, facts: FileFacts, node: Node) -> None:
    scope = next((c for c in node.named_children if c.type == "scoped_identifier"), None)
    if scope is None:
        return
    path = _text(source, scope).replace(" ", "")
    if any(c.type == "asterisk" for c in node.named_children):
        path += ".*"
    if path and path not in facts.java_imports:
        facts.java_imports.append(path)


# --------------------------------------------------------------------------- declarations


def _declare_fields(source: bytes, table: _SymbolTable, node: Node) -> None:
    exported = _is_public(source, node)
    constant = _has_word(source, node, "static") and _has_word(source, node, "final")
    for declarator in (c for c in node.named_children if c.type == "variable_declarator"):
        name_node = declarator.child_by_field_name("name")
        if name_node is None:
            continue
        table.add(_text(source, name_node), "constant" if constant else "variable", _line(declarator), exported)


# --------------------------------------------------------------------------- calls


def _callee(source: bytes, call: Node) -> Optional[str]:
    name_node = call.child_by_field_name("name")
    if name_node is None:
        return None
    return _text(source, name_node)[:120] or None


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
            if node.type == "method_invocation":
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
    """Spring mapping annotations sit in the declaration's `modifiers`."""
    modifiers = _modifiers(declaration)
    if modifiers is None:
        return
    for annotation in modifiers.named_children:
        if annotation.type not in ("annotation", "marker_annotation"):
            continue
        name_node = annotation.child_by_field_name("name")
        if name_node is None:
            continue
        simple = _text(source, name_node).rsplit(".", 1)[-1]
        method = _ROUTE_ANNOTATIONS.get(simple)
        if method is None:
            continue
        arguments = annotation.child_by_field_name("arguments")
        path = _first_string(source, arguments) if arguments is not None else None
        if not path or not path.startswith("/"):
            continue
        facts.routes.append(Route(method=method, path=path, line=_line(annotation)))


# --------------------------------------------------------------------------- summary


def _java_summary(text: str) -> str:
    """The first doc comment above the first type declaration, minus licence and author lines."""
    lines: list[str] = []
    in_block = False
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if line.startswith(("package ", "import ")) and not lines:
            continue
        if in_block:
            body = line.lstrip("*").strip()
            if body.endswith("*/"):
                in_block = False
                body = body[:-2].strip()
            elif body.startswith("/"):
                in_block = False
                continue
            if body:
                lines.append(body)
            if not in_block:
                break
            continue
        if line.startswith("/**"):
            in_block = not line.endswith("*/")
            body = line[3:].lstrip("*").strip()
            if body:
                lines.append(body)
            if body.endswith("*/"):
                in_block = False
                lines[-1] = lines[-1][:-2].strip()
                break
            continue
        if line.startswith(("class ", "public ", "@", "interface ", "enum ", "record ")) and lines:
            break
    summary = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if any(marker in summary.lower() for marker in _JAVA_SUMMARY_SKIP):
        return ""
    return summary[:160]


# --------------------------------------------------------------------------- entry point


def analyze_java_parsed(path: str, source: str) -> FileFacts:
    """Same `FileFacts` shape as the Python, JS/TS and Go parsers."""
    text = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language="java", lines=line_count(text))
    facts.summary = _java_summary(text)

    parser = Parser(_language())
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node
    if root.has_error:
        facts.parse_error = "Java source has syntax errors; facts may be incomplete."

    table = _SymbolTable()
    for node in _walk(root):
        kind = node.type
        if kind == "import_declaration":
            _collect_import(source_bytes, facts, node)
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
        elif kind == "field_declaration":
            _declare_fields(source_bytes, table, node)

    for route in facts.routes:
        table.add(route.label, "route", route.line, True)

    facts.symbols = table.sorted()
    facts.function_calls = _function_calls(source_bytes, root)
    return facts
