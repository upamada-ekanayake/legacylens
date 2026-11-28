"""Static analysis of Python and JS/TS sources: imports, top-level symbols, and HTTP route links.

Every fact emitted here is read from source text: Python via the `ast` module, JS/TS via regexes
over comment-stripped source. Unresolved imports are reported as such and never guessed, and a
symbol reference is only recorded when the name is actually defined in the target file.
"""

import ast
import posixpath
import re
import sys
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Optional

from .graph_engine import assign_risk_levels, find_cycles
from .models import CodeEdge, CodeNode, CycleInfo, SymbolInfo, SymbolKind

PY_EXTENSIONS = (".py",)
JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_STDLIB = frozenset(sys.stdlib_module_names)
SUPPORTED_EXTENSIONS = PY_EXTENSIONS + JS_EXTENSIONS
MAX_SYMBOLS_PER_FILE = 80
MAX_EXTERNAL_IMPORTS = 25
MAX_SUMMARY_CHARS = 160
PREVIEW_MAX_LINES = 400
PREVIEW_MAX_CHARS = 24_000  # per file
PREVIEW_MAX_LINE_CHARS = 400  # minified lines are cut so previews stay readable
PREVIEW_TOTAL_CHARS = 600_000  # per graph; later files get no preview once the budget is spent

Language = Literal["python", "typescript", "javascript"]

_ID = r"[A-Za-z_$][\w$]*"
_CONSTANT_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_PY_ROUTE_DECORATORS = set(_HTTP_METHODS) | {"route", "api_route", "websocket"}
_SUMMARY_SKIP = ("eslint", "@ts-", "prettier", "istanbul", "jshint", "global ", "@flow", "copyright", "spdx", "@license", "#region")


def is_supported(path: str) -> bool:
    return path.lower().endswith(SUPPORTED_EXTENSIONS)


def language_of(path: str) -> Language:
    lower = path.lower()
    if lower.endswith(PY_EXTENSIONS):
        return "python"
    return "typescript" if lower.endswith((".ts", ".tsx")) else "javascript"


# --------------------------------------------------------------------------- data


@dataclass(frozen=True)
class PyImport:
    module: str  # dotted name without leading dots
    level: int  # number of leading dots (0 = absolute)
    names: tuple[tuple[str, Optional[str]], ...] = ()  # (name, asname) for `from module import name as asname`
    alias: Optional[str] = None  # local name bound by `import module as alias` / `import module`


@dataclass
class JsImport:
    names: set[str] = field(default_factory=set)  # named imports (original exported names)
    default: bool = False
    namespace_aliases: set[str] = field(default_factory=set)  # `import * as ns` / `const ns = require()`


@dataclass(frozen=True)
class Route:
    method: str  # GET/POST/... or ANY
    path: str
    line: int

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"


@dataclass(frozen=True)
class HttpCall:
    method: Optional[str]  # None when the request method could not be read from source
    path: str


@dataclass
class FileFacts:
    path: str
    language: Language
    lines: int
    summary: str = ""
    symbols: list[SymbolInfo] = field(default_factory=list)
    default_export: Optional[str] = None
    py_imports: list[PyImport] = field(default_factory=list)
    js_imports: dict[str, JsImport] = field(default_factory=dict)
    attr_uses: dict[str, set[str]] = field(default_factory=dict)  # python: local name -> attributes accessed
    js_text: str = ""  # comment-stripped JS/TS source (for alias.member lookups)
    routes: list[Route] = field(default_factory=list)
    http_calls: list[HttpCall] = field(default_factory=list)
    parse_error: Optional[str] = None  # set when the file could not be parsed at all


def line_count(source: str) -> int:
    """Lines as editors and `ast` count them (\\r\\n, \\r or \\n), unlike str.splitlines()."""
    parts = re.split(r"\r\n|\r|\n", source)
    if parts and parts[-1] == "":
        parts.pop()
    return len(parts)


class _SymbolTable:
    """Collects top-level symbols in source order; the first definition of a name wins (TS overloads,
    redefinitions). Definitions nested in if/try blocks or functions are intentionally not listed."""

    def __init__(self) -> None:
        self.items: dict[str, SymbolInfo] = {}

    def add(self, name: str, kind: SymbolKind, line: int, exported: bool) -> None:
        existing = self.items.get(name)
        if existing is None:
            self.items[name] = SymbolInfo(name=name, kind=kind, line=max(1, line), exported=exported)
        elif exported:
            existing.exported = True

    def mark_exported(self, name: str) -> bool:
        if name in self.items:
            self.items[name].exported = True
            return True
        return False

    def sorted(self) -> list[SymbolInfo]:
        return sorted(self.items.values(), key=lambda s: (s.line, s.name))[:MAX_SYMBOLS_PER_FILE]


def _first_meaningful_line(text: str) -> str:
    for raw in text.splitlines():
        line = raw.strip().lstrip("*").strip()
        if not line or line.startswith("@") or line.lower().startswith(_SUMMARY_SKIP):
            continue
        return line[:MAX_SUMMARY_CHARS]
    return ""


# --------------------------------------------------------------------------- python


def _str_const(node: Optional[ast.AST]) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _join_route(prefix: str, path: str) -> str:
    return (prefix.rstrip("/") + path) if prefix else path


def _py_route(dec: ast.expr, prefixes: dict[str, str]) -> Optional[Route]:
    """FastAPI/Flask-style `@router.post("/x")`, `@app.route("/x", methods=["POST"])`."""
    if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute) or not dec.args:
        return None
    attr = dec.func.attr
    path = _str_const(dec.args[0])
    if attr not in _PY_ROUTE_DECORATORS or not path or not path.startswith("/"):
        return None
    owner = dec.func.value
    prefix = prefixes.get(owner.id, "") if isinstance(owner, ast.Name) else ""
    if attr in _HTTP_METHODS:
        method = attr.upper()
    elif attr == "websocket":
        method = "WS"
    else:
        # Flask `.route()` and FastAPI `.api_route()` default to GET when `methods=` is omitted.
        method = "GET"
        for kw in dec.keywords:
            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                methods = [m.upper() for m in (_str_const(e) for e in kw.value.elts) if m]
                method = methods[0] if len(methods) == 1 else "ANY"
    return Route(method=method, path=_join_route(prefix, path), line=dec.lineno)


def analyze_python(path: str, source: str) -> FileFacts:
    source = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language="python", lines=line_count(source))
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:  # e.g. Python 2 syntax: keep the node, report why it has no facts
        facts.parse_error = f"SyntaxError at line {exc.lineno}: {exc.msg}" if exc.lineno else f"SyntaxError: {exc.msg}"
        return facts
    except (ValueError, RecursionError, MemoryError) as exc:
        facts.parse_error = "Source nests too deeply to parse" if isinstance(exc, RecursionError) else f"Unparsable source: {exc}"
        return facts

    doc = ast.get_docstring(tree)
    facts.summary = _first_meaningful_line(doc) if doc else ""

    explicit_all: Optional[set[str]] = None
    prefixes: dict[str, str] = {}  # router variable -> URL prefix (APIRouter(prefix=), Blueprint(url_prefix=))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if "__all__" in names and isinstance(node.value, (ast.List, ast.Tuple)):
                explicit_all = {s for s in (_str_const(e) for e in node.value.elts) if s}
            if isinstance(node.value, ast.Call):
                for kw in node.value.keywords:
                    prefix = _str_const(kw.value)
                    if kw.arg in ("prefix", "url_prefix") and prefix and prefix.startswith("/"):
                        for name in names:
                            prefixes[name] = prefix

    def exported(name: str) -> bool:
        return name in explicit_all if explicit_all is not None else not name.startswith("_")

    table = _SymbolTable()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            table.add(node.name, "function", node.lineno, exported(node.name))
            for dec in node.decorator_list:
                route = _py_route(dec, prefixes)
                if route:
                    facts.routes.append(route)
        elif isinstance(node, ast.ClassDef):
            table.add(node.name, "class", node.lineno, exported(node.name))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and not (target.id.startswith("__") and target.id.endswith("__")):
                    kind: SymbolKind = "constant" if _CONSTANT_NAME.match(target.id) else "variable"
                    table.add(target.id, kind, node.lineno, exported(target.id))
    for route in facts.routes:
        table.add(route.label, "route", route.line, True)
    facts.symbols = table.sorted()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or (alias.name if "." not in alias.name else None)
                facts.py_imports.append(PyImport(alias.name, 0, alias=local))
        elif isinstance(node, ast.ImportFrom):
            facts.py_imports.append(
                PyImport(node.module or "", node.level, tuple((a.name, a.asname) for a in node.names))
            )
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            facts.attr_uses.setdefault(node.value.id, set()).add(node.attr)
    return facts


# --------------------------------------------------------------------------- js / ts


def strip_js_comments(src: str) -> str:
    """Remove // and /* */ comments while keeping strings and every newline (line numbers stay valid)."""
    out: list[str] = []
    i, n = 0, len(src)
    quote: Optional[str] = None
    while i < n:
        c = src[i]
        if quote is None:
            nxt = src[i + 1] if i + 1 < n else ""
            if c == "/" and nxt == "/":
                j = src.find("\n", i)
                i = n if j == -1 else j
                continue
            if c == "/" and nxt == "*":
                j = src.find("*/", i + 2)
                j = n if j == -1 else j + 2
                out.append("\n" * src.count("\n", i, j))
                i = j
                continue
            if c in "'\"`":
                quote = c
            out.append(c)
        else:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if c == quote or (c == "\n" and quote != "`"):
                quote = None
        i += 1
    return "".join(out)


def _js_string_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of every string and template-literal body in comment-stripped JS/TS.

    Matches that start inside one (e.g. `import x from "y"` written inside a template literal)
    are not code and must not become imports, exports or symbols.
    """
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            start = i
            i += 1
            while i < n and text[i] != c and not (text[i] == "\n" and c != "`"):
                i += 2 if text[i] == "\\" else 1
            spans.append((start + 1, i))  # body only: the module specifier's own quotes stay outside
        i += 1
    return spans


def _outside_strings(spans: list[tuple[int, int]]) -> Callable[[int], bool]:
    starts = [s for s, _ in spans]

    def ok(pos: int) -> bool:
        k = bisect_right(starts, pos) - 1
        return k < 0 or pos >= spans[k][1]

    return ok


_JS_DESTRUCTURED_EXPORT = re.compile(r"^export\s+(?:const|let|var)\s+([{\[])([^}\]=]*)[}\]]\s*(?::[^=\n]+)?=", re.M)


def _destructured_names(body: str) -> list[str]:
    """`a, b: c, d = 1, ...rest` -> [a, c, d, rest] (the local bindings an export creates)."""
    names: list[str] = []
    for part in body.split(","):
        part = part.strip().removeprefix("...").split("=", 1)[0].strip()
        binding = part.split(":", 1)[1].strip() if ":" in part else part
        if re.fullmatch(_ID, binding):
            names.append(binding)
    return names


def _js_summary(source: str) -> str:
    """First line of a leading /** */ or // comment block, after directives like "use client"."""
    text = source.lstrip("\ufeff")
    while True:
        stripped = text.lstrip()
        directive = re.match(r"""^(?:#![^\n]*|(['"])use [\w ]+\1;?)""", stripped)
        if not directive:
            break
        text = stripped[directive.end():]
    text = text.lstrip()
    if text.startswith("/*"):
        end = text.find("*/")
        return _first_meaningful_line(text[2 : end if end != -1 else None])
    lines: list[str] = []
    for line in text.splitlines():
        if not line.strip().startswith("//"):
            break
        lines.append(line.strip()[2:])
    return _first_meaningful_line("\n".join(lines))


_JS_DECL = re.compile(
    rf"^(?P<export>export\s+(?P<default>default\s+)?)?(?:declare\s+)?(?:"
    rf"(?:async\s+)?function\s*\*?\s*(?P<fname>{_ID})"
    rf"|(?:abstract\s+)?class\s+(?P<cname>{_ID})"
    rf"|interface\s+(?P<iname>{_ID})"
    rf"|type\s+(?P<tname>{_ID})\s*(?:<[^=\n]*>)?\s*="
    rf"|(?:const\s+)?enum\s+(?P<ename>{_ID})"
    rf"|(?P<vkw>const|let|var)\s+(?P<vname>{_ID}))",
    re.M,
)
_JS_FUNCTION_VALUE = re.compile(
    rf"\s*(?::[^=\n]+)?=\s*(?:async\s+)?(?:function\b|(?:<[^>\n]*>\s*)?\([^)]*\)\s*(?::[^=\n]+)?=>|{_ID}\s*=>)"
)
_JS_EXPORT_LIST = re.compile(r"^export\s+(?:type\s+)?\{([^}]*)\}(?!\s*from)", re.M)
_JS_EXPORT_DEFAULT_NAME = re.compile(rf"^export\s+default\s+({_ID})\s*;?\s*$", re.M)
_JS_CJS_EXPORT = re.compile(rf"^(?:module\.)?exports\.({_ID})\s*=", re.M)
_JS_CJS_OBJECT = re.compile(r"^module\.exports\s*=\s*\{([^}]*)\}", re.M)

_JS_IMPORT_FROM = re.compile(r"""\bimport\s+(?:type\s+)?([\w$*{}\s,]+?)\s*\bfrom\s*['"]([^'"\n]+)['"]""")
_JS_IMPORT_BARE = re.compile(r"""\bimport\s*['"]([^'"\n]+)['"]""")
_JS_REEXPORT = re.compile(r"""\bexport\s+(?:type\s+)?(\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s*from\s*['"]([^'"\n]+)['"]""")
_JS_REQUIRE_BIND = re.compile(r"""\b(?:const|let|var)\s+(\{[^}]*\}|[\w$]+)\s*=\s*require\(\s*['"]([^'"\n]+)['"]\s*\)""")
_JS_REQUIRE = re.compile(r"""\brequire\(\s*['"]([^'"\n]+)['"]\s*\)""")
_JS_DYNAMIC_IMPORT = re.compile(r"""\bimport\(\s*['"]([^'"\n]+)['"]\s*\)""")

_JS_FETCH = re.compile(r"""\bfetch\(\s*([`'"])([^\n]*?)\1""")
_JS_AXIOS = re.compile(r"""\baxios\.(get|post|put|patch|delete|head)\(\s*([`'"])([^\n]*?)\2""")
_JS_METHOD_OPTION = re.compile(r"""\bmethod\s*:\s*[`'"]([A-Za-z]+)[`'"]""")
_JS_SERVER_ROUTE = re.compile(r"""\b(?:app|router|server)\.(get|post|put|patch|delete|all)\(\s*[`'"](/[^`'"\n]*)[`'"]""")


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _brace_names(body: str) -> list[tuple[str, str]]:
    """`a, b as c, type D` -> [(a, a), (b, c), (D, D)] as (original, alias)."""
    pairs: list[tuple[str, str]] = []
    for part in body.split(","):
        part = re.sub(r"^\s*type\s+", "", part).strip()
        m = re.fullmatch(rf"({_ID})\s*(?:as\s+({_ID}))?", part)
        if m:
            pairs.append((m.group(1), m.group(2) or m.group(1)))
    return pairs


def _normalize_client_path(raw: str) -> Optional[str]:
    s = re.sub(r"\$\{[^}]*\}", "{}", raw)
    s = s.split("?", 1)[0].split("#", 1)[0]
    scheme = re.match(r"^[a-z][a-z0-9+.-]*://[^/]+", s, re.I)
    if scheme:
        s = s[scheme.end():]
    while s.startswith("{}"):
        s = s[2:]
    if not s.startswith("/"):
        return None
    s = s.rstrip("/")
    return s or None


def analyze_js(path: str, source: str) -> FileFacts:
    source = source.lstrip("\ufeff")
    facts = FileFacts(path=path, language=language_of(path), lines=line_count(source))
    facts.summary = _js_summary(source)
    text = strip_js_comments(source)
    facts.js_text = text
    code = _outside_strings(_js_string_spans(text))

    def find(pattern: re.Pattern[str]) -> list[re.Match[str]]:
        """Matches whose keyword is in code, not inside a string or template literal."""
        return [m for m in pattern.finditer(text) if code(m.start())]

    table = _SymbolTable()
    for m in find(_JS_DECL):
        is_export = bool(m.group("export"))
        line = _line_of(text, m.start())
        if m.group("fname"):
            name, kind = m.group("fname"), "function"
        elif m.group("cname"):
            name, kind = m.group("cname"), "class"
        elif m.group("iname"):
            name, kind = m.group("iname"), "interface"
        elif m.group("tname"):
            name, kind = m.group("tname"), "type"
        elif m.group("ename"):
            name, kind = m.group("ename"), "enum"
        else:
            name = m.group("vname")
            if _JS_FUNCTION_VALUE.match(text, m.end()):
                kind = "function"
            elif m.group("vkw") == "const" and _CONSTANT_NAME.match(name):
                kind = "constant"
            else:
                kind = "variable"
        table.add(name, kind, line, is_export)
        if m.group("default") and kind in ("function", "class"):
            facts.default_export = name

    for m in find(_JS_DESTRUCTURED_EXPORT):
        for name in _destructured_names(m.group(2)):
            kind: SymbolKind = "constant" if _CONSTANT_NAME.match(name) else "variable"
            table.add(name, kind, _line_of(text, m.start()), True)
    for m in find(_JS_EXPORT_LIST):
        for original, alias in _brace_names(m.group(1)):
            table.mark_exported(original)
            if alias == "default":
                facts.default_export = original
            elif alias != original and original in table.items:
                # `export { a as b }`: importers ask for `b`, which is the parsed definition of `a`
                source_symbol = table.items[original]
                table.add(alias, source_symbol.kind, source_symbol.line, True)
    for m in find(_JS_EXPORT_DEFAULT_NAME):
        if table.mark_exported(m.group(1)):
            facts.default_export = m.group(1)
    for m in find(_JS_CJS_EXPORT):
        name = m.group(1)
        if not table.mark_exported(name):
            kind = "function" if _JS_FUNCTION_VALUE.match(text, m.end() - 1) else "variable"
            table.add(name, kind, _line_of(text, m.start()), True)
    for m in find(_JS_CJS_OBJECT):
        for part in m.group(1).split(","):
            key = part.split(":", 1)[0].strip()
            value = part.split(":", 1)[1].strip() if ":" in part else key
            if re.fullmatch(_ID, key) and not table.mark_exported(key) and not table.mark_exported(value):
                table.add(key, "variable", _line_of(text, m.start()), True)

    for m in find(_JS_SERVER_ROUTE):
        method = "ANY" if m.group(1) == "all" else m.group(1).upper()
        route = Route(method=method, path=m.group(2).rstrip("/") or "/", line=_line_of(text, m.start()))
        facts.routes.append(route)
        table.add(route.label, "route", route.line, True)
    facts.symbols = table.sorted()

    def imp(spec: str) -> JsImport:
        return facts.js_imports.setdefault(spec, JsImport())

    for m in find(_JS_IMPORT_FROM):
        clause, record = m.group(1).strip(), imp(m.group(2))
        ns = re.search(r"\*\s*as\s+([\w$]+)", clause)
        if ns:
            record.namespace_aliases.add(ns.group(1))
        braces = re.search(r"\{([^}]*)\}", clause)
        if braces:
            for original, _alias in _brace_names(braces.group(1)):
                if original == "default":
                    record.default = True
                else:
                    record.names.add(original)
        head = clause.split("{", 1)[0].split("*", 1)[0].strip().rstrip(",").strip()
        if head and re.fullmatch(_ID, head):
            record.default = True
    for m in find(_JS_IMPORT_BARE):
        imp(m.group(1))
    for m in find(_JS_REEXPORT):
        record = imp(m.group(2))
        if m.group(1).startswith("{"):
            record.names.update(original for original, _ in _brace_names(m.group(1)[1:-1]) if original != "default")
    for m in find(_JS_REQUIRE_BIND):
        binding, record = m.group(1), imp(m.group(2))
        if binding.startswith("{"):
            for part in binding[1:-1].split(","):
                key = part.split(":", 1)[0].strip()
                if re.fullmatch(_ID, key):
                    record.names.add(key)
        else:
            record.namespace_aliases.add(binding)
    for pattern in (_JS_REQUIRE, _JS_DYNAMIC_IMPORT):
        for m in find(pattern):
            imp(m.group(1))

    for m in find(_JS_FETCH):
        client_path = _normalize_client_path(m.group(2))
        if not client_path:
            continue
        rest = text[m.end() : m.end() + 400]
        rest = rest.split(");", 1)[0]
        if rest.lstrip().startswith(","):
            option = _JS_METHOD_OPTION.search(rest)
            method: Optional[str] = option.group(1).upper() if option else None
        else:
            method = "GET"
        facts.http_calls.append(HttpCall(method=method, path=client_path))
    for m in find(_JS_AXIOS):
        client_path = _normalize_client_path(m.group(3))
        if client_path:
            facts.http_calls.append(HttpCall(method=m.group(1).upper(), path=client_path))
    return facts


def analyze_file(path: str, source: str) -> FileFacts:
    return analyze_python(path, source) if path.lower().endswith(PY_EXTENSIONS) else analyze_js(path, source)


# --------------------------------------------------------------------------- resolution


def _python_module_index(paths: list[str]) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Index dotted module names to file paths: exact (full path) and by suffix."""
    exact: dict[str, str] = {}
    suffix: dict[str, list[str]] = {}
    for path in paths:
        if not path.endswith(".py"):
            continue
        parts = path[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            continue
        exact[".".join(parts)] = path
        for i in range(1, len(parts)):
            suffix.setdefault(".".join(parts[i:]), []).append(path)
    return exact, suffix


def _lookup(name: str, level: int, exact: dict[str, str], suffix: dict[str, list[str]]) -> Optional[str]:
    if not name:
        return None
    if name in exact:
        return exact[name]
    # Suffix fallback handles src/ layouts (`requests.models` -> src/requests/models.py). Never apply it
    # to stdlib names: `import json` must not become an edge to some utils/json.py in the repo.
    if not level and name.split(".", 1)[0] not in _STDLIB and len(suffix.get(name, [])) == 1:
        return suffix[name][0]
    return None


def _resolve_python(
    path: str, imp: PyImport, exact: dict[str, str], suffix: dict[str, list[str]]
) -> tuple[dict[str, set[str]], dict[str, str]]:
    """Return ({target file: names requested from it}, {local alias: target file})."""
    if imp.level:
        base = posixpath.dirname(path).split("/") if "/" in path else []
        up = imp.level - 1
        if up > len(base):
            return {}, {}
        base = base[: len(base) - up] if up else base
        module = ".".join(p for p in (".".join(base), imp.module) if p)
    else:
        module = imp.module

    targets: dict[str, set[str]] = {}
    aliases: dict[str, str] = {}
    module_file = _lookup(module, imp.level, exact, suffix)
    if imp.names:
        # `from pkg import sub` where `sub` is a module depends on pkg/sub.py, not on pkg/__init__.py
        # (Python loads every package's __init__ implicitly). The package file is only a target when
        # a name really comes from it, or for `import *`.
        for name, asname in imp.names:
            if name == "*":
                if module_file:
                    targets.setdefault(module_file, set())
                continue
            submodule = _lookup(f"{module}.{name}" if module else name, imp.level, exact, suffix)
            if submodule:
                targets.setdefault(submodule, set())
                aliases[asname or name] = submodule
            elif module_file:
                targets.setdefault(module_file, set()).add(name)
    elif module_file:
        targets.setdefault(module_file, set())
        if imp.alias:
            aliases[imp.alias] = module_file

    targets.pop(path, None)
    return targets, {k: v for k, v in aliases.items() if v != path}


# `@/x` and `~/x` path aliases (Next.js, Vite, Nuxt defaults) are tried against these roots.
_ALIAS_PREFIXES = ("@/", "~/")
_ALIAS_ROOTS = ("", "src/", "frontend/", "frontend/src/")


def _resolve_js(path: str, spec: str, known: set[str]) -> Optional[str]:
    if spec.startswith(_ALIAS_PREFIXES):
        return _resolve_js_alias(path, spec[2:], known)
    if not spec.startswith("."):
        return None  # external package: never guess
    base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    return _match_js_file(base, path, known)


def _resolve_js_alias(path: str, rest: str, known: set[str]) -> Optional[str]:
    """Resolve `@/rest` / `~/rest` only to a file that exists in the analyzed set.

    The importer's own project root wins (longest root that is an ancestor of `path`), so
    `frontend/components/A.tsx` importing `@/lib/api` gets `frontend/lib/api.ts`. If only
    unrelated roots match and they disagree, the import stays external instead of guessing.
    """
    if not rest or rest.startswith("/") or ".." in rest.split("/"):
        return None
    matches: list[tuple[str, str]] = []
    for root in _ALIAS_ROOTS:
        hit = _match_js_file(posixpath.normpath(root + rest), path, known)
        if hit and all(hit != h for _, h in matches):
            matches.append((root, hit))
    ancestors = sorted((m for m in matches if path.startswith(m[0])), key=lambda m: len(m[0]), reverse=True)
    # "" is an ancestor of every file, so only prefer it when no deeper project root matched
    deep = [m for m in ancestors if m[0]]
    if deep:
        return deep[0][1]
    if len(matches) == 1:
        return matches[0][1]
    return None


def _match_js_file(base: str, path: str, known: set[str]) -> Optional[str]:
    options = [base]
    options += [base + ext for ext in JS_EXTENSIONS]
    options += [posixpath.join(base, "index" + ext) for ext in JS_EXTENSIONS]
    stem, ext = posixpath.splitext(base)
    if ext in (".js", ".jsx"):  # TS projects often import "./x.js" for an "x.ts" file
        options += [stem + e for e in (".ts", ".tsx")]
    for option in options:
        if option in known and option != path:
            return option
    return None


_PATH_PARAM = re.compile(r"^(\{[^}]*\}|<[^>]*>|:\w+)$")


def route_matches(route_path: str, client_path: str) -> bool:
    """Segment-wise match where `{id}`, `<int:id>`, `:id` and client `${...}` are wildcards.
    At least one literal segment must agree, so `/{x}` never matches everything."""
    a = [s for s in route_path.strip("/").split("/") if s]
    b = [s for s in client_path.strip("/").split("/") if s]
    if not a or len(a) != len(b):
        return False
    literal = False
    for route_seg, client_seg in zip(a, b):
        if _PATH_PARAM.match(route_seg) or client_seg == "{}" or _PATH_PARAM.match(client_seg):
            continue
        if route_seg != client_seg:
            return False
        literal = True
    return literal


def source_preview(source: str) -> tuple[str, bool]:
    """Leading lines of `source`, verbatim except for caps. Returns (preview, truncated)."""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    kept: list[str] = []
    used = 0
    truncated = False
    for line in lines:
        if len(kept) >= PREVIEW_MAX_LINES or used + len(line) > PREVIEW_MAX_CHARS:
            truncated = True
            break
        if len(line) > PREVIEW_MAX_LINE_CHARS:
            line = line[:PREVIEW_MAX_LINE_CHARS] + " …"
            truncated = True
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept), truncated


def build_graph(files: dict[str, str]) -> tuple[list[CodeNode], list[CodeEdge], list[CycleInfo]]:
    """Build nodes/edges from {path: source}. Edges only connect files that exist in `files`."""
    paths = sorted(p for p in files if is_supported(p))
    known = set(paths)
    exact, suffix = _python_module_index(paths)
    facts = {p: analyze_file(p, files[p]) for p in paths}
    defined = {p: {s.name for s in f.symbols if s.kind != "route"} for p, f in facts.items()}

    edge_data: dict[tuple[str, str], tuple[str, set[str]]] = {}

    def add_edge(source: str, target: str, relation: str, symbols: set[str]) -> None:
        if source == target:
            return
        current = edge_data.get((source, target))
        if current is None:
            edge_data[(source, target)] = (relation, set(symbols))
        else:
            # an import beats an HTTP call when both link the same pair
            edge_data[(source, target)] = ("imports" if "imports" in (current[0], relation) else current[0], current[1] | symbols)

    externals: dict[str, list[str]] = {}
    for path, f in facts.items():
        ext: list[str] = []
        if f.language == "python":
            for imp in f.py_imports:
                targets, aliases = _resolve_python(path, imp, exact, suffix)
                if not targets:
                    label = "." * imp.level + imp.module if (imp.level or imp.module) else ""
                    if label and label != "__future__" and label not in ext:
                        ext.append(label)
                    continue
                for target, names in targets.items():
                    add_edge(path, target, "imports", names & defined[target])
                for alias, target in aliases.items():
                    add_edge(path, target, "imports", f.attr_uses.get(alias, set()) & defined[target])
        else:
            for spec, record in f.js_imports.items():
                target = _resolve_js(path, spec, known)
                if target is None:
                    if spec not in ext:
                        ext.append(spec)
                    continue
                symbols = record.names & defined[target]
                if record.default and facts[target].default_export:
                    symbols.add(facts[target].default_export)  # type: ignore[arg-type]
                for alias in record.namespace_aliases:
                    used = set(re.findall(rf"(?<![\w$.]){re.escape(alias)}\.({_ID})", f.js_text))
                    symbols |= used & defined[target]
                add_edge(path, target, "imports", symbols)
        externals[path] = ext[:MAX_EXTERNAL_IMPORTS]

        for call in f.http_calls:
            for other, other_facts in facts.items():
                if other == path:
                    continue
                for route in other_facts.routes:
                    method_ok = route.method == "ANY" or call.method is None or route.method == call.method
                    if method_ok and route_matches(route.path, call.path):
                        add_edge(path, other, "calls", {route.label})

    nodes: list[CodeNode] = []
    preview_budget = PREVIEW_TOTAL_CHARS
    for p, f in facts.items():
        preview, preview_truncated = source_preview(files[p])
        if len(preview) > preview_budget:
            preview, preview_truncated = None, True  # type: ignore[assignment]
        else:
            preview_budget -= len(preview)
        nodes.append(
            CodeNode(
                id=p,
                label=posixpath.basename(p),
                kind="file",
                path=p,
                summary=f.summary,
                language=f.language,
                lines=f.lines,
                symbols=f.symbols,
                external_imports=externals.get(p, []),
                source_preview=preview,
                source_preview_truncated=preview_truncated,
                parse_error=f.parse_error,
            )
        )
    edges = [
        CodeEdge(source=s, target=t, relation=rel, symbols=sorted(syms))  # type: ignore[arg-type]
        for (s, t), (rel, syms) in sorted(edge_data.items())
    ]
    assign_risk_levels(nodes, edges)
    return nodes, edges, find_cycles(nodes, edges)
