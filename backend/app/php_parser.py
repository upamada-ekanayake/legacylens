"""V3: read PHP with Tree-sitter and return the same `FileFacts` as the other language scanners.

`analyze_php_parsed` is called by `parser.analyze_file` for every `.php` file. Facts come only from
Tree-sitter nodes, never from guesses.

Honest limitations (also documented in the tests):

* **No rename detection.** A symbol that disappears is only reported by `/api/compare` as removed.
* **Routes are framework patterns.** Laravel `Route::get/post/...` calls and Symfony `#[Route(...)]`
  attributes are read. CodeIgniter, raw PHP routing and routes built at run time are missed.
* **Only the first method of a Symfony attribute is used.** `#[Route('/x', methods: ['GET','POST'])]`
  records `GET`.
* **Class-level route prefixes are not joined.** A `#[Route('/api')]` or `Route::prefix(...)` group
  does not change the method paths.
* **Dynamic includes are not resolved.** `require_once $file;` and `require_once __DIR__ . '/' . $name;`
  yield no path. A literal like `require_once __DIR__ . '/x.php';` keeps only the quoted part.
* **Imports make no file edges.** `use App\\Models\\User` names a class; includes name a file, but that
  file is not linked here.
* **All type declarations count as exported.** PHP has no file-level visibility; a class, interface,
  trait or enum declared here is treated as part of the file's API.
"""

from __future__ import annotations

import re
from typing import Iterator, Optional

from tree_sitter import Language, Node, Parser

import tree_sitter_php

from .parser import FileFacts, Route, _SymbolTable, line_count

_LANGUAGE: Optional[Language] = None
_LARAVEL_METHODS = {"get", "post", "put", "patch", "delete", "options", "any"}
_TYPE_KINDS = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "trait_declaration": "class",
    "enum_declaration": "enum",
}
_INCLUDE_TYPES = (
    "require_expression",
    "require_once_expression",
    "include_expression",
    "include_once_expression",
)
_CALL_TYPES = ("function_call_expression", "scoped_call_expression", "member_call_expression")


def _language() -> Language:
    global _LANGUAGE
    if _LANGUAGE is None:
        _LANGUAGE = Language(tree_sitter_php.language_php())
    return _LANGUAGE


def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _unquote(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    return raw


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        stack.extend(reversed(current.named_children))
        yield current


def _child(node: Node, *types: str) -> Optional[Node]:
    return next((c for c in node.named_children if c.type in types), None)


def _is_private(source: bytes, node: Node) -> bool:
    """PHP defaults to `public`: only an explicit `private` hides a member."""
    return any(_text(source, child) == "private" for child in node.children)


# --------------------------------------------------------------------------- imports


def _add_path(facts: FileFacts, path: str) -> None:
    clean = path.strip().lstrip("\\")
    if clean and clean not in facts.php_imports:
        facts.php_imports.append(clean)


def _collect_use(source: bytes, facts: FileFacts, node: Node) -> None:
    prefix_node = _child(node, "namespace_name")
    prefix = _text(source, prefix_node) if prefix_node is not None else ""
    for clause in (c for c in node.named_children if c.type == "namespace_use_clause"):
        name = _child(clause, "qualified_name", "name")
        if name is not None:
            _add_path(facts, _text(source, name))
    group = _child(node, "namespace_use_group")
    if group is not None:
        for clause in (c for c in group.named_children if c.type == "namespace_use_clause"):
            name = _child(clause, "name", "qualified_name")
            if name is not None:
                _add_path(facts, f"{prefix}\\{_text(source, name)}" if prefix else _text(source, name))


def _collect_include(source: bytes, facts: FileFacts, node: Node) -> None:
    if any(inner.type == "variable_name" for inner in _walk(node)):
        return  # `require_once $file;` or `__DIR__ . '/' . $name`: no static path
    literal = next((inner for inner in _walk(node) if inner.type == "string"), None)
    if literal is None:
        return
    path = _unquote(_text(source, literal)).strip()
    if path and path not in facts.php_includes:
        facts.php_includes.append(path)


# --------------------------------------------------------------------------- calls


def _callee(source: bytes, call: Node) -> Optional[str]:
    if call.type == "function_call_expression":
        function = call.child_by_field_name("function")
        if function is None:
            return None
        text = _text(source, function)
    else:
        name = call.child_by_field_name("name")
        if name is None:
            return None
        text = _text(source, name)
    text = text.rsplit("\\", 1)[-1].strip()
    if not text or not re.fullmatch(r"[A-Za-z_][\w]*", text):
        return None
    return text[:120]


def _defined_functions(source: bytes, root: Node) -> list[tuple[str, Optional[Node]]]:
    found: list[tuple[str, Optional[Node]]] = []
    for node in _walk(root):
        if node.type in ("function_definition", "method_declaration"):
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
            if node.type in _CALL_TYPES:
                callee = _callee(source, node)
                if callee and callee not in seen:
                    seen.append(callee)
        previous = calls.get(name, [])
        calls[name] = previous + [c for c in seen if c not in previous]
    return {name: sorted(values) for name, values in sorted(calls.items())}


# --------------------------------------------------------------------------- routes


def _first_string(source: bytes, node: Node) -> Optional[str]:
    for inner in _walk(node):
        if inner.type == "string":
            return _unquote(_text(source, inner))
    return None


def _laravel_routes(source: bytes, facts: FileFacts, call: Node) -> None:
    scope = call.child_by_field_name("scope")
    name = call.child_by_field_name("name")
    if scope is None or name is None:
        return
    if _text(source, scope).rsplit("\\", 1)[-1] != "Route":
        return
    method = _text(source, name).lower()
    if method not in _LARAVEL_METHODS:
        return
    arguments = call.child_by_field_name("arguments")
    path = _first_string(source, arguments) if arguments is not None else None
    if not path:
        return
    facts.routes.append(Route(method="ANY" if method == "any" else method.upper(), path=path, line=_line(call)))


def _attribute_routes(source: bytes, facts: FileFacts, declaration: Node) -> None:
    """Symfony `#[Route('/x', methods: ['GET'])]` on a method."""
    for attribute_list in (c for c in declaration.named_children if c.type == "attribute_list"):
        for group in (c for c in attribute_list.named_children if c.type == "attribute_group"):
            for attribute in (c for c in group.named_children if c.type == "attribute"):
                name_node = _child(attribute, "name", "qualified_name")
                if name_node is None or _text(source, name_node).rsplit("\\", 1)[-1] != "Route":
                    continue
                arguments = _child(attribute, "arguments")
                path = _first_string(source, arguments) if arguments is not None else None
                if not path:
                    continue
                method = "ANY"
                if arguments is not None:
                    for inner in _walk(arguments):
                        if inner.type == "array_creation_expression":
                            first = _first_string(source, inner)
                            if first and re.fullmatch(r"[A-Za-z]+", first):
                                method = first.upper()
                            break
                facts.routes.append(Route(method=method, path=path, line=_line(attribute)))


# --------------------------------------------------------------------------- summary


def _php_summary(text: str) -> str:
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(("/**", "/*", "//")):
            body = re.sub(r"^/?\*+/?", "", line).lstrip("*").strip()
            if body and not body.startswith("@") and "copyright" not in body.lower() and "license" not in body.lower():
                lines.append(body)
            continue
        if lines and not line.startswith(("<?php", "#[", "use ", "namespace ")):
            break
    summary = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return summary[:160]


# --------------------------------------------------------------------------- entry point


def analyze_php_parsed(path: str, source: str) -> FileFacts:
    """Same `FileFacts` shape as the Python, JS/TS, Go, Java and C# parsers."""
    text = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language="php", lines=line_count(text))
    facts.summary = _php_summary(text)

    parser = Parser(_language())
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node
    if root.has_error:
        facts.parse_error = "PHP source has syntax errors; facts may be incomplete."

    table = _SymbolTable()
    for node in _walk(root):
        kind = node.type
        if kind == "namespace_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None and not facts.php_namespace:
                facts.php_namespace = _text(source_bytes, name_node)
        elif kind == "namespace_use_declaration":
            _collect_use(source_bytes, facts, node)
        elif kind in _INCLUDE_TYPES:
            _collect_include(source_bytes, facts, node)
        elif kind in _TYPE_KINDS:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                table.add(_text(source_bytes, name_node), _TYPE_KINDS[kind], _line(node), True)
        elif kind == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                table.add(_text(source_bytes, name_node), "function", _line(node), True)
        elif kind == "method_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source_bytes, name_node)
                table.add(name, "function", _line(node), not _is_private(source_bytes, node))
            _attribute_routes(source_bytes, facts, node)
        elif kind == "property_declaration":
            exported = not _is_private(source_bytes, node)
            for element in (c for c in node.named_children if c.type == "property_element"):
                name_node = element.child_by_field_name("name")
                if name_node is None:
                    continue
                name = _text(source_bytes, name_node).lstrip("$")
                table.add(name, "variable", _line(element), exported)
        elif kind == "scoped_call_expression":
            _laravel_routes(source_bytes, facts, node)

    for route in facts.routes:
        table.add(route.label, "route", route.line, True)

    facts.symbols = table.sorted()
    facts.function_calls = _function_calls(source_bytes, root)
    return facts
