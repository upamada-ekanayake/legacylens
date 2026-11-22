"""`@/` and `~/` path aliases connect files instead of leaving isolated islands (Next.js / Vite / Nuxt)."""

from app.parser import build_graph


def _edges(files: dict[str, str]) -> set[tuple[str, str]]:
    _, edges, _ = build_graph(files)
    return {(e.source, e.target) for e in edges}


def _externals(files: dict[str, str], path: str) -> list[str]:
    nodes, _, _ = build_graph(files)
    return next(n for n in nodes if n.id == path).external_imports


def test_at_alias_resolves_from_src_root_with_symbols() -> None:
    files = {
        "src/app/page.tsx": 'import { Button } from "@/components/Button";\nexport default function Page() { return Button; }\n',
        "src/components/Button.tsx": "export function Button() { return null; }\n",
    }
    _, edges, _ = build_graph(files)
    edge = next(e for e in edges if e.source == "src/app/page.tsx")
    assert edge.target == "src/components/Button.tsx" and edge.symbols == ["Button"]
    assert _externals(files, "src/app/page.tsx") == []


def test_tilde_alias_and_directory_index_files() -> None:
    files = {
        "src/main.ts": 'import { api } from "~/lib";\nimport { fmt } from "~/lib/format";\nconsole.log(api, fmt);\n',
        "src/lib/index.ts": "export const api = 1;\n",
        "src/lib/format.js": "export function fmt() {}\n",
    }
    assert _edges(files) == {("src/main.ts", "src/lib/index.ts"), ("src/main.ts", "src/lib/format.js")}


def test_alias_resolves_at_repo_root_and_in_frontend_folders() -> None:
    files = {
        "app/page.tsx": 'import { a } from "@/lib/a";\n',
        "lib/a.ts": "export const a = 1;\n",
        "frontend/components/Workbench.tsx": 'import { b } from "@/lib/api";\nimport { c } from "@/lib/types";\n',
        "frontend/lib/api.ts": "export const b = 1;\n",
        "frontend/src/lib/types.ts": "export const c = 1;\n",
    }
    assert _edges(files) == {
        ("app/page.tsx", "lib/a.ts"),
        ("frontend/components/Workbench.tsx", "frontend/lib/api.ts"),
        ("frontend/components/Workbench.tsx", "frontend/src/lib/types.ts"),
    }


def test_importers_own_project_root_wins() -> None:
    # Both lib/api.ts and frontend/lib/api.ts exist: a frontend file means its own frontend/lib/api.ts.
    files = {
        "frontend/components/A.tsx": 'import { x } from "@/lib/api";\n',
        "frontend/lib/api.ts": "export const x = 1;\n",
        "lib/api.ts": "export const x = 2;\n",
    }
    assert _edges(files) == {("frontend/components/A.tsx", "frontend/lib/api.ts")}


def test_ambiguous_alias_is_left_external_not_guessed() -> None:
    # A root-level importer with matches under both "" and "src/": tsconfig decides, so do not pick one.
    files = {
        "app.ts": 'import { x } from "@/util";\n',
        "util.ts": "export const x = 1;\n",
        "src/util.ts": "export const x = 2;\n",
    }
    assert _edges(files) == set()
    assert _externals(files, "app.ts") == ["@/util"]


def test_unknown_alias_targets_and_scoped_packages_stay_external() -> None:
    files = {
        "src/a.ts": 'import { z } from "@/missing/thing";\nimport { q } from "@scope/pkg";\nimport { r } from "@/../escape";\n',
        "src/b.ts": "export const z = 1;\n",
    }
    assert _edges(files) == set()
    assert set(_externals(files, "src/a.ts")) == {"@/missing/thing", "@scope/pkg", "@/../escape"}
