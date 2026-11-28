"""JS/TS constructs the scanner must read correctly (and code-looking text it must ignore)."""

from app.models import CodeEdge, CodeNode
from app.parser import build_graph

LIB = (
    "export const A = 1;\n"
    "export function plain() {}\n"
    "export async function fetchIt() {}\n"
    "export function* gen() {}\n"
    "export default class Widget {}\n"
    "export interface Props { a: number }\n"
    "export type Id = string;\n"
    "export enum Color { Red }\n"
    "export abstract class Base {}\n"
    "export declare const D: number;\n"
    "export const enum Mode { On }\n"
    "export const arrow = async <T,>(x: T): Promise<T> => x;\n"
    "export const { left, right: renamed, ...rest } = pair();\n"
    "export const [first, second] = list();\n"
    "const hidden = 1;\n"
    "export { hidden as shown };\n"
)


def _edge(source: str, files: dict[str, str]) -> CodeEdge | None:
    _, edges, _ = build_graph({"src/lib.ts": LIB, **files})
    return next((e for e in edges if e.source == source), None)


def _symbols(path: str, files: dict[str, str]) -> dict[str, str]:
    nodes, _, _ = build_graph(files)
    node: CodeNode = next(n for n in nodes if n.id == path)
    return {s.name: s.kind for s in node.symbols or []}


def test_declaration_forms_are_symbols() -> None:
    kinds = _symbols("src/lib.ts", {"src/lib.ts": LIB})
    assert kinds["fetchIt"] == "function" and kinds["gen"] == "function" and kinds["arrow"] == "function"
    assert kinds["Widget"] == kinds["Base"] == "class"
    assert kinds["Props"] == "interface" and kinds["Id"] == "type" and kinds["Color"] == kinds["Mode"] == "enum"
    assert kinds["D"] == "constant"
    # destructured exports bind the local names, not the keys
    assert {"left", "renamed", "rest", "first", "second"} <= set(kinds) and "right" not in kinds
    # `export { hidden as shown }` makes `shown` importable
    assert kinds["shown"] == kinds["hidden"] == "variable"


def test_import_forms_carry_the_names_they_use() -> None:
    cases = {
        'import {\n  A,\n  plain,\n} from "./lib";\n': ["A", "plain"],
        'import type { Props, Id } from "./lib";\n': ["Id", "Props"],
        'import { type Props, A } from "./lib";\n': ["A", "Props"],
        'import Widget, { gen } from "./lib";\n': ["Widget", "gen"],
        'import * as L from "./lib";\nL.plain(); L.Color.Red;\n': ["Color", "plain"],
        'export { A, plain as p } from "./lib";\n': ["A", "plain"],
        'const { A } = require("./lib");\n': ["A"],
        'import { arrow, left, renamed, first, shown } from "./lib";\n': ["arrow", "first", "left", "renamed", "shown"],
    }
    for source, names in cases.items():
        edge = _edge("src/use.ts", {"src/use.ts": source})
        assert edge is not None and edge.symbols == sorted(names), (source, edge)


def test_whole_module_forms_make_an_edge_without_names() -> None:
    for source in ('export * from "./lib";\n', 'export * as ns from "./lib";\n', 'const m = await import("./lib");\n', 'import "./lib";\n'):
        edge = _edge("src/use.ts", {"src/use.ts": source})
        assert edge is not None and edge.symbols == [], source


def test_code_inside_strings_and_comments_is_ignored() -> None:
    # Regression: an import written inside a template literal created a dependency that does not exist.
    for source in (
        'const help = `import { A } from "./lib"`;\n',
        "const multi = `\nexport const Fake = 1;\nimport { plain } from './lib';\n`;\n",
        "const s = 'import { A } from \"./lib\"';\n",
        '// import { A } from "./lib";\n/* import { plain } from "./lib" */\n',
        'const t = "require(\'./lib\')";\n',
    ):
        assert _edge("src/use.ts", {"src/use.ts": source}) is None, source
    kinds = _symbols("src/use.ts", {"src/use.ts": "const multi = `\nexport const Fake = 1;\n`;\nexport const Real = 2;\n"})
    assert "Fake" not in kinds and kinds["Real"] == "variable"  # constants need UPPER_CASE names


def test_strings_do_not_hide_the_code_after_them() -> None:
    # `//` inside a string, escaped quotes and a closed template literal must not swallow the import.
    for source in (
        'const u = "http://x"; import { A } from "./lib";\n',
        "const q = 'it\\'s'; import { A } from './lib';\n",
        'const t = `a ${1} b`;\nimport { A } from "./lib";\n',
    ):
        edge = _edge("src/use.ts", {"src/use.ts": source})
        assert edge is not None and edge.symbols == ["A"], source


def test_http_calls_inside_strings_are_not_calls() -> None:
    server = 'from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get("/api/items")\ndef items():\n    return []\n'
    _, edges, _ = build_graph({"api.py": server, "web/a.ts": 'const doc = `fetch("/api/items")`;\n', "web/b.ts": 'fetch("/api/items");\n'})
    calls = {(e.source, e.target) for e in edges if e.relation == "calls"}
    assert calls == {("web/b.ts", "api.py")}
