"""V2 prototype: read JS/TS with Tree-sitter instead of the V1 regex scanner.

The function `analyze_js_ts_parsed` returns the same `FileFacts` object as `parser.analyze_js`, so it drops in
behind `parser.analyze_file` with one switch:

    LEGACYLENS_TS_PARSER=1 python -m pytest

It also fills `FileFacts.function_calls` (function name -> callees written in its body), which the regex scanner
cannot provide. Nothing here guesses: a fact is emitted only when a Tree-sitter node states it.

Run it directly to print the function calls of the real Workbench component:

    cd backend && python -m app.treesitter_probe
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator, Optional

from tree_sitter import Language, Node, Parser

import tree_sitter_javascript as _ts_javascript
import tree_sitter_typescript as _ts_typescript

from .parser import (
    _CONSTANT_NAME,
    FileFacts,
    HttpCall,
    JsImport,
    Route,
    _SymbolTable,
    _js_summary,
    _normalize_client_path,
    line_count,
    strip_js_comments,
)

_LANGUAGE_CACHE: dict[str, Language] = {}
_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_ROUTE_OWNERS = {"app", "router", "server"}
# Node types that hold a declaration but are not one themselves.
_WRAPPERS = {"export_statement", "ambient_declaration", "declare_statement"}
_FUNCTION_VALUES = {"function", "function_expression", "arrow_function", "generator_function"}


def _language(path: str) -> Language:
    lower = path.lower()
    key = "tsx" if lower.endswith(".tsx") else "typescript" if lower.endswith(".ts") else "javascript"
    lang = _LANGUAGE_CACHE.get(key)
    if lang is None:
        if key == "tsx":
            lang = Language(_ts_typescript.language_tsx())
        elif key == "typescript":
            lang = Language(_ts_typescript.language_typescript())
        else:
            lang = Language(_ts_javascript.language())
        _LANGUAGE_CACHE[key] = lang
    return lang


def _parser_for(path: str) -> Parser:
    return Parser(_language(path))


def _children(node: Node) -> Iterator[Node]:
    yield from node.named_children


def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _line(node: Node) -> int:
    return node.start_point.row + 1


def _unquote(raw: str) -> str:
    """`"x"`, `'x'` and `` `x` `` -> x; any other node text is returned unchanged."""
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"`":
        return raw[1:-1]
    return raw


def _specifier_value(source: bytes, node: Node) -> Optional[str]:
    """The module path of an import/export/require argument, only when it is a plain string."""
    if node.type not in ("string", "template_string"):
        return None
    return _unquote(_text(source, node))


def _name_text(source: bytes, node: Node) -> Optional[str]:
    if node.type in (
        "identifier",
        "property_identifier",
        "type_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
    ):
        return _text(source, node)
    return None


# --------------------------------------------------------------------------- declarations


def _declaration_nodes(source: bytes, node: Node) -> list[Node]:
    """Unwrap `export`, `declare` and `default` wrappers down to the nodes that declare names."""
    found: list[Node] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in _WRAPPERS:
            declaration = current.child_by_field_name("declaration")
            if declaration is not None:
                stack.append(declaration)
            else:  # `ambient_declaration` has no `declaration` field, only children
                stack.extend(_children(current))
            if current.type == "export_statement":
                value = current.child_by_field_name("value")
                if value is not None:
                    found.append(value)
            continue
        found.append(current)
    return found


def _pattern_names(source: bytes, node: Node) -> list[str]:
    """Binding names in an object or array pattern: `{a, b: c, ...d}` -> a, c, d."""
    names: list[str] = []
    stack = [node]
    while stack:
        current = stack.pop()
        kind = current.type
        if kind in ("identifier", "shorthand_property_identifier_pattern"):
            names.append(_text(source, current))
        elif kind == "pair_pattern":
            value = current.child_by_field_name("value")
            if value is not None:
                stack.append(value)
            else:  # `{a: string}` has no binding; skip the key
                pass
        elif kind == "rest_pattern":
            stack.extend(_children(current))
        elif kind in ("object_pattern", "array_pattern", "assignment_pattern"):
            stack.extend(_children(current))
    return names


def _is_function_value(node: Node) -> bool:
    return node.type in _FUNCTION_VALUES


def _declare(
    source: bytes,
    table: _SymbolTable,
    node: Node,
    exported: bool,
    facts: Optional[FileFacts] = None,
) -> None:
    """Add every name declared by `node` to the symbol table."""
    kind = node.type

    if kind in ("function_declaration", "generator_function_declaration"):
        name = node.child_by_field_name("name")
        if name is not None:
            table.add(_text(source, name), "function", _line(node), exported)
        return

    if kind in ("class_declaration", "abstract_class_declaration", "class"):
        name = node.child_by_field_name("name")
        if name is not None:
            table.add(_text(source, name), "class", _line(node), exported)
        return

    if kind in ("interface_declaration", "type_alias_declaration"):
        name = node.child_by_field_name("name")
        if name is not None:
            table.add(_text(source, name), "interface" if kind == "interface_declaration" else "type", _line(node), exported)
        return

    if kind == "enum_declaration":
        name = node.child_by_field_name("name")
        if name is not None:
            table.add(_text(source, name), "enum", _line(node), exported)
        return

    if kind in ("lexical_declaration", "variable_declaration"):
        keyword = (node.children[0].type if node.children else "const") if node.type == "lexical_declaration" else "var"
        for declarator in (c for c in _children(node) if c.type == "variable_declarator"):
            name_node = declarator.child_by_field_name("name")
            value = declarator.child_by_field_name("value")
            if name_node is None:
                continue
            if name_node.type in ("object_pattern", "array_pattern"):
                for name in _pattern_names(source, name_node):
                    var_kind = "constant" if _CONSTANT_NAME.match(name) else "variable"
                    table.add(name, var_kind, _line(declarator), exported)
                continue
            if name_node.type != "identifier":
                continue
            name = _text(source, name_node)
            if _is_function_value(value) if value is not None else False:
                var_kind = "function"
            elif keyword == "const" and _CONSTANT_NAME.match(name):
                var_kind = "constant"
            else:
                var_kind = "variable"
            table.add(name, var_kind, _line(declarator), exported)
        return

    if kind == "method_definition":
        name = node.child_by_field_name("name")
        if name is not None:
            text = _text(source, name)
            if re.fullmatch(r"[A-Za-z_$][\w$]*", text):
                table.add(text, "function", _line(node), exported)
        return


def _declares_a_name(node: Node) -> bool:
    return node.type in (
        "function_declaration",
        "generator_function_declaration",
        "class_declaration",
        "abstract_class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
        "lexical_declaration",
        "variable_declaration",
    )


# --------------------------------------------------------------------------- module specs


def _import_record(facts: FileFacts, spec: str) -> JsImport:
    return facts.js_imports.setdefault(spec, JsImport())


def _string_argument(source: bytes, call: Node) -> Optional[str]:
    args = call.child_by_field_name("arguments")
    if args is None:
        return None
    for child in _children(args):
        return _specifier_value(source, child)
    return None


def _collect_import(source: bytes, facts: FileFacts, statement: Node) -> None:
    """`import ... from "x"`, `import "x"`, `import x = require("y")`."""
    clause = next((c for c in _children(statement) if c.type == "import_clause"), None)
    spec_node = next((c for c in _children(statement) if c.type == "string"), None)
    if spec_node is None:
        # `const x = require("y")` style is handled by _collect_require; TS `import x = require()` too.
        require_call = next((c for c in _children(statement) if c.type == "call_expression"), None)
        if require_call is not None:
            spec = _string_argument(source, require_call)
            if spec:
                _import_record(facts, spec)
        return
    spec = _unquote(_text(source, spec_node))
    record = _import_record(facts, spec)
    if clause is None:
        return  # side-effect import: the edge exists, no names

    for child in _children(clause):
        if child.type == "identifier":
            record.default = True
        elif child.type == "namespace_import":
            for inner in _children(child):
                name = _name_text(source, inner)
                if name:
                    record.namespace_aliases.add(name)
        elif child.type == "named_imports":
            for specifier in (c for c in _children(child) if c.type == "import_specifier"):
                name_node = specifier.child_by_field_name("name")
                if name_node is None:
                    continue
                name = _text(source, name_node)
                if name == "default":
                    record.default = True
                else:
                    record.names.add(name)


def _collect_require(source: bytes, facts: FileFacts, call: Node) -> bool:
    function = call.child_by_field_name("function")
    if function is None or function.type != "identifier" or _text(source, function) != "require":
        return False
    spec = _string_argument(source, call)
    if not spec:
        return False
    record = _import_record(facts, spec)
    declarator = call.parent
    if declarator is not None and declarator.type == "variable_declarator":
        name_node = declarator.child_by_field_name("name")
        if name_node is not None:
            if name_node.type in ("object_pattern", "array_pattern"):
                for name in _pattern_names(source, name_node):
                    record.names.add(name)
            elif name_node.type == "identifier":
                record.namespace_aliases.add(_text(source, name_node))
    return True


def _collect_dynamic_import(source: bytes, facts: FileFacts, call: Node) -> bool:
    function = call.child_by_field_name("function")
    if function is None or function.type != "import":
        return False
    spec = _string_argument(source, call)
    if spec:
        _import_record(facts, spec)
    return True


def _collect_export_from(source: bytes, facts: FileFacts, statement: Node) -> None:
    """`export { a, b } from "x"`, `export * from "x"`, `export * as ns from "x"`."""
    spec_node = statement.child_by_field_name("source")
    if spec_node is not None:
        spec = _specifier_value(source, spec_node)
        if not spec:
            return
        record = _import_record(facts, spec)
        clause = next((c for c in _children(statement) if c.type == "export_clause"), None)
        if clause is not None:
            for specifier in (c for c in _children(clause) if c.type == "export_specifier"):
                name_node = specifier.child_by_field_name("name")
                if name_node is None:
                    continue
                name = _text(source, name_node)
                if name == "default":
                    record.default = True
                else:
                    record.names.add(name)
        # `export * as ns from` and `export * from` carry no name; the edge is still real.


def _collect_export_statement(
    source: bytes,
    facts: FileFacts,
    table: _SymbolTable,
    statement: Node,
) -> None:
    if statement.child_by_field_name("source") is not None:
        _collect_export_from(source, facts, statement)
        return

    clause = next((c for c in _children(statement) if c.type == "export_clause"), None)
    if clause is not None:
        for specifier in (c for c in _children(clause) if c.type == "export_specifier"):
            name_node = specifier.child_by_field_name("name")
            if name_node is None:
                continue
            original = _text(source, name_node)
            alias_node = specifier.child_by_field_name("alias")
            alias = _text(source, alias_node) if alias_node is not None else original
            table.mark_exported(original)
            if alias == "default":
                facts.default_export = original
            elif alias != original:
                existing = table.items.get(original)
                if existing is not None:
                    table.add(alias, existing.kind, existing.line, True)
        return

    is_default = _text(source, statement).lstrip().startswith("export default")
    declarations = [n for n in _declaration_nodes(source, statement) if _declares_a_name(n)]
    for declaration in declarations:
        _declare(source, table, declaration, True, facts)
        if is_default:
            name = declaration.child_by_field_name("name")
            if name is not None:
                facts.default_export = _text(source, name)
    if declarations:
        return
    # `export default <identifier>`: only a named reference can be marked.
    for child in _children(statement):
        if child.type == "identifier":
            if is_default and table.mark_exported(_text(source, child)):
                facts.default_export = _text(source, child)
            return


def _collect_commonjs(source: bytes, facts: FileFacts, table: _SymbolTable, statement: Node) -> bool:
    """`module.exports = { a, b }`, `module.exports.x = ...`, `exports.x = ...`."""
    assignment = next((c for c in _children(statement) if c.type == "assignment_expression"), None)
    if assignment is None:
        return False
    left = assignment.child_by_field_name("left")
    right = assignment.child_by_field_name("right")
    if left is None or right is None or left.type != "member_expression":
        return False

    chain = _member_chain(source, left)
    if chain is None:
        return False
    parts = chain
    if parts == ["module", "exports"]:
        if right.type == "object":
            for prop in _children(right):
                key_node = prop.child_by_field_name("key") if prop.type == "pair" else prop
                value_node = prop.child_by_field_name("value") if prop.type == "pair" else prop
                key = _name_text(source, key_node) if key_node is not None else None
                if not key:
                    continue
                existing = table.items.get(key)
                if existing is None:
                    target = value_node if value_node is not None else prop
                    kind = "function" if target.type in _FUNCTION_VALUES else "variable"
                    table.add(key, kind, _line(prop), True)
                else:
                    existing.exported = True
        return True
    if parts[:2] == ["module", "exports"] or parts[0] == "exports":
        name = parts[-1]
        if name != "exports":
            kind = "function" if right.type in _FUNCTION_VALUES else "variable"
            if not table.mark_exported(name):
                table.add(name, kind, _line(statement), True)
        return True
    return False


def _member_chain(source: bytes, node: Node) -> Optional[list[str]]:
    parts: list[str] = []
    current: Optional[Node] = node
    while current is not None and current.type == "member_expression":
        prop = current.child_by_field_name("property")
        if prop is None:
            return None
        parts.append(_text(source, prop))
        current = current.child_by_field_name("object")
    if current is None or current.type != "identifier":
        return None
    parts.append(_text(source, current))
    parts.reverse()
    return parts


# --------------------------------------------------------------------------- HTTP


def _literal_argument(source: bytes, call: Node, index: int = 0) -> Optional[str]:
    args = call.child_by_field_name("arguments")
    if args is None:
        return None
    literals = [c for c in _children(args)]
    if index >= len(literals):
        return None
    return _specifier_value(source, literals[index])


def _option_method(source: bytes, call: Node) -> Optional[str]:
    args = call.child_by_field_name("arguments")
    if args is None:
        return None
    options = [c for c in _children(args)]
    if len(options) < 2 or options[1].type != "object":
        return None
    for pair in _children(options[1]):
        if pair.type != "pair":
            continue
        key = pair.child_by_field_name("key")
        value = pair.child_by_field_name("value")
        if key is None or value is None or _text(source, key) != "method":
            continue
        method = _unquote(_text(source, value)).strip().upper()
        if method:
            return method
    return None


def _http_calls(source: bytes, facts: FileFacts, call: Node) -> None:
    function = call.child_by_field_name("function")
    if function is None:
        return

    if function.type == "identifier" and _text(source, function) == "fetch":
        raw = _literal_argument(source, call, 0)
        if raw is None:
            return
        path = _normalize_client_path(raw)
        if not path:
            return
        method = _option_method(source, call) or "GET"
        facts.http_calls.append(HttpCall(method=method, path=path))
        return

    if function.type != "member_expression":
        return
    chain = _member_chain(source, function)
    if not chain or len(chain) < 2:
        return
    owner, method_name = chain[0], chain[1]
    if owner == "axios" and method_name in _HTTP_METHODS:
        raw = _literal_argument(source, call, 0)
        path = _normalize_client_path(raw) if raw else None
        if path:
            facts.http_calls.append(HttpCall(method=method_name.upper(), path=path))
        return
    if owner in _ROUTE_OWNERS and (method_name in _HTTP_METHODS or method_name == "all"):
        raw = _literal_argument(source, call, 0)
        path = _normalize_client_path(raw) if raw else None
        if not path:
            return
        method = "ANY" if method_name == "all" else method_name.upper()
        route = Route(method=method, path=(path.rstrip("/") or "/"), line=_line(call))
        facts.routes.append(route)


# --------------------------------------------------------------------------- function calls


def _callee_text(source: bytes, call: Node) -> Optional[str]:
    """The called name: `run` for `run()`, `then` for `api.then()` (the member's own property)."""
    function = call.child_by_field_name("function")
    if function is None:
        return None
    if function.type == "member_expression":
        property_node = function.child_by_field_name("property")
        text = _name_text(source, property_node) if property_node is not None else None
    else:
        text = _text(source, function).split("\n", 1)[0].strip()
    return (text[:120] or None) if text else None


def _defined_functions(source: bytes, root: Node) -> list[tuple[str, Optional[Node]]]:
    """(name, body node) for every function this file defines by name, at any depth."""
    found: list[tuple[str, Optional[Node]]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in ("function_declaration", "generator_function_declaration"):
            name = node.child_by_field_name("name")
            if name is not None:
                found.append((_text(source, name), node.child_by_field_name("body")))
        elif node.type == "method_definition":
            name = node.child_by_field_name("name")
            text = _text(source, name) if name is not None else ""
            if re.fullmatch(r"[A-Za-z_$][\w$]*", text):
                found.append((text, node.child_by_field_name("body")))
        elif node.type == "variable_declarator":
            name = node.child_by_field_name("name")
            value = node.child_by_field_name("value")
            if name is not None and name.type == "identifier" and value is not None and _is_function_value(value):
                found.append((_text(source, name), value.child_by_field_name("body")))
        stack.extend(node.named_children)
    return found


def _function_calls(source: bytes, root: Node) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {}
    for name, body in _defined_functions(source, root):
        if body is None:
            continue
        seen: list[str] = []
        stack = [body]
        while stack:
            node = stack.pop()
            if node.type == "call_expression":
                callee = _callee_text(source, node)
                if callee and callee not in seen:
                    seen.append(callee)
            stack.extend(node.named_children)
        previous = calls.get(name, [])
        calls[name] = previous + [c for c in seen if c not in previous]
    return {name: sorted(values) for name, values in sorted(calls.items())}


# --------------------------------------------------------------------------- entry point


def analyze_js_ts_parsed(path: str, source: str) -> FileFacts:
    """Same `FileFacts` as `parser.analyze_js`, read from a Tree-sitter tree."""
    text = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language=_language_of(path), lines=line_count(text))
    facts.summary = _js_summary(text)
    facts.js_text = strip_js_comments(text)  # build_graph reads `alias.member` uses from here
    assert facts.js_text is not None

    parser = _parser_for(path)
    tree = parser.parse(text.encode("utf-8"))
    root = tree.root_node
    source_bytes = text.encode("utf-8")

    table = _SymbolTable()
    for statement in _children(root):
        kind = statement.type
        if kind == "import_statement":
            _collect_import(source_bytes, facts, statement)
        elif kind == "export_statement":
            _collect_export_statement(source_bytes, facts, table, statement)
        elif kind == "expression_statement":
            for child in _children(statement):
                if child.type == "assignment_expression":
                    _collect_commonjs(source_bytes, facts, table, statement)
        elif kind in ("lexical_declaration", "variable_declaration", "function_declaration",
                      "generator_function_declaration", "class_declaration", "abstract_class_declaration",
                      "interface_declaration", "type_alias_declaration", "enum_declaration"):
            _declare(source_bytes, table, statement, False, facts)
# require(), import() and fetch/axios/route calls can sit at any depth, so one full walk collects them.
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "call_expression":
            if not _collect_require(source_bytes, facts, node) and not _collect_dynamic_import(source_bytes, facts, node):
                _http_calls(source_bytes, facts, node)
        stack.extend(node.named_children)

    for route in facts.routes:
        table.add(route.label, "route", route.line, True)

    facts.symbols = table.sorted()
    facts.function_calls = _function_calls(source_bytes, root)
    return facts


def _language_of(path: str) -> str:
    lower = path.lower()
    return "typescript" if lower.endswith((".ts", ".tsx")) else "javascript"


def _main() -> None:
    target = Path(__file__).resolve().parents[2] / "frontend" / "components" / "Workbench.tsx"
    source = target.read_text(encoding="utf-8")
    facts = analyze_js_ts_parsed("frontend/components/Workbench.tsx", source)
    print(f"{target.name}: {len(facts.symbols)} symbols, {len(facts.function_calls)} functions with calls")
    for name, calls in facts.function_calls.items():
        print(f"  {name} -> {', '.join(calls) if calls else '(no calls)'}")


if __name__ == "__main__":
    _main()
