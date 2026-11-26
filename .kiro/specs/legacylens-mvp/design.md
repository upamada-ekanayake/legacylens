# LegacyLens Technical Design

## 1. High-Level Architecture
- **Frontend (`frontend/`):** Next.js 16 (App Router) + TypeScript + Tailwind CSS v4
  - Command bar: GitHub URL + "Analyze Repo", "Load Sample"; sample auto-loads on first visit; `?repo=<url>` deep links
  - Interactive dependency graph (layered DAG or radial blast view, zoom/pan/fit, filters, legend, cycle indicators)
  - Blast-Radius Inspector: risk score, direct/transitive dependents, parsed symbols, imports, symbol usage, cycles
  - Exports: Copy Markdown report, SARIF 2.1.0, JSON blast manifest; Simulate Diff modal
  - Archaeologist AI panel: text chat (primary), Web Speech voice input/output, collapsible agent trace
- **Backend (`backend/`):** Python 3.11+ + FastAPI + Pydantic v2
  - `GET /health`, `GET /api/status` (AI provider availability; never returns key material)
  - `POST /api/analyze`: repo URL or sample → parser + graph builder → `GraphPayload`
  - `GET|POST /api/sample`: shortcut for the bundled sample
  - `POST /api/impact`: blast radius for a node of the posted graph (falls back to the sample graph)
  - `POST /api/ask`: grounded multi-agent answer (Architecture + Dependency agents in parallel → Narrative agent)
- **Kiro Integration (`.kiro/`):**
  - `.kiro/steering/`: product, tech, and structure rules
  - `.kiro/specs/`: this spec (requirements, design, tasks)
  - `.kiro/hooks/`: post-edit checks, failing-check surfacing, pre-push release gate, API-contract sync (see §6)

## 2. Data Contracts (Core Schemas)
Source of truth: `backend/app/models.py`; mirrored in `frontend/lib/types.ts`. New fields are optional with defaults so older payloads still validate.
- `SymbolInfo`: `name`, `kind` (`function` | `class` | `constant` | `variable` | `interface` | `type` | `enum` | `route`), `line` (real 1-based source line), `exported`
- `CodeNode`: `id`, `label`, `kind` (`file` | `module` | `symbol`), `path`, `summary` (module docstring / leading comment), `risk_level` (from fan-in), `language`, `lines`, `symbols[]`, `external_imports[]` (imports that did not resolve to an analyzed file), `source_preview` (verbatim leading lines: ≤ 400 lines / 24 KB per file, lines > 400 chars cut, 600 KB per graph; `null` once the graph budget is spent), `source_preview_truncated`, `parse_error` (why a file yielded no facts, e.g. `SyntaxError at line 3: …` for Python 2 code; also surfaced as a graph warning). The frontend strips `source_preview` before posting nodes back to `/api/impact` and `/api/ask`.
- Posted graphs (`ImpactRequest.nodes/edges`, `AskRequest.graph` as `PostedGraph`) are capped at 500 nodes / 10,000 edges, so oversized payloads get a 422.
- `ImpactRequest.target_id` is 1–1000 characters; an id that is not in the posted nodes returns 404.
- `CodeEdge`: `source`, `target`, `relation` (`imports` | `calls` | `extends`), `symbols[]` (names defined in `target` that `source` references)
- `CycleInfo`: `nodes[]` (members of the strongly connected component, sorted; not an import path), `description` (`Circular dependency between N files: a, b, c`). The UI lists members as a set; the Cycle Breaker computes the real shortest loop path.
- `GraphPayload`: `source_type`, `repo_name`, `truncated`, `truncation_notice`, `nodes`, `edges`, `cycles`, `ingestion` (`sample` | `git-trees` | `contents`), `ref`, `cached`, `warnings[]`
- `ImpactReport`: `target_id`, `direct_impacts`, `transitive_impacts`, `risk_score` (0–100, a **heuristic**: 20 per direct + 10 per transitive dependent, capped at 100; labeled as such in the UI), `notes`, `direct_symbol_usage` (dependent → referenced symbols)
- `AskResponse`: `answer`, `referenced_nodes` (validated against the graph), `agent_trace` *(optional, rendered as a collapsible panel)*, `available` (false only when no key is configured), `error` (non-transient provider failure: rejected key, unknown model, malformed response), `fallback` (true when a transient failure (429/quota, timeout, network, 5xx) was answered deterministically from the graph: blast radius with symbol usage, cycles, computed refactoring order; marked in `agent_trace`, never cached)

## 3. Parsing & Grounding Rules
- Python: `ast` — top-level `def`/`class`/assignments (constants = `UPPER_CASE`), `__all__` / leading `_` decide `exported`; FastAPI/Flask route decorators incl. `APIRouter(prefix=)` / `Blueprint(url_prefix=)`; `from x import a` and `alias.attr` uses resolve symbol references.
- JS/TS: regex over comment-stripped source (strings and line numbers preserved) — exported/top-level declarations, export lists, default exports, CommonJS exports; named/default/namespace imports, re-exports, `require`; Express routes; `fetch`/`axios` literal paths.
- `from pkg import name` targets `pkg/name.py` when `name` is a submodule. The package's `__init__.py` is a target only when a name really comes from it, for `import *`, or for `import pkg` (Python loads every package's `__init__` implicitly, so it is not a dependency of the import). Before this rule, psf/requests showed an 11-file cycle; the real one has 8 files.
- An edge is only emitted between files in the analyzed set; a symbol reference only when the name is defined in the target; unresolved imports are listed as external, never guessed.
- Dependency-first refactoring order (`graph_engine.dependency_order`): Kahn's algorithm on the cycle-condensed graph, dependencies first, ties by path; each cycle is one "change together" step. Supplied to the agents as a computed fact so they never invent an order.
- HTTP `calls` edges require a matching method (or an unreadable client method) and at least one literal path segment in common; `{id}`, `<int:id>`, `:id`, `${…}` act as wildcards.

## 4. Error Handling, Caching & Demo Resilience
- Validate URLs and request payloads via Pydantic schemas (`400`/`422` for bad inputs).
- Ingestion: repo metadata → Git Trees API (one call) → raw.githubusercontent.com bodies; Contents API walk if Trees is unavailable. 404/private, rate-limit (403/429), empty repo (409), unknown ref, and 10 s timeout each map to an actionable message.
- Caches (in-process TTL + LRU, `backend/app/cache.py`): analyses for `ANALYZE_CACHE_TTL_SECONDS` (default 300, 32 entries); successful AI answers for `ASK_CACHE_TTL_SECONDS` (default 300, 128 entries) keyed by question + provider + exact graph facts. Failed and deterministic-fallback answers are never cached, so the next request retries the live LLM. Impact is pure in-memory computation (milliseconds), so it is not cached.
- The bundled sample is real source parsed once per process (no network), so it works offline and during rate limits.
- Instant first paint / cold-start resilience (frontend):
  - `frontend/lib/sample-graph.json` is the parser's sample output, written by `python -m app.export_sample`. `tests/test_frontend_snapshot.py` fails on any drift. It initializes the workbench state, so the graph is in the prerendered HTML.
  - `frontend/lib/graphAlgo.ts` ports `compute_blast_radius` (same BFS, risk formula, code-point sort, notes text). Selection shows that result in 0 ms, then adopts the engine's `POST /api/impact` result.
  - `withWakeRetry` retries 502/503/504/network errors with back-off (about 45 s, covering a free-tier cold start) and surfaces "Syncing engine…" instead of blocking.
  - The same module computes refactoring waves (topological levels over the cycle-condensed graph), the shortest cycle path, cycle-break plans (single imports whose removal leaves no cycle, else a greedy cut set, each verified by re-running SCC detection), symbol/route-level what-if impact, and cross-language bridges (`calls` edges between Python and TS/JS files).
- Health badge: `architectureHealth(graph)` in `graphAlgo.ts` (weights in `HEALTH_WEIGHTS`), cross-checked against a Python re-implementation in `tests/test_graph_features.py`.
- Mermaid export: `frontend/lib/mermaid.ts` (no runtime imports). Node ids `n0…` follow code-point order of file ids; edges inside one SCC are `-.->|cycle|`.
- Refactor diff: `frontend/lib/refactorDiff.ts`. `pickExtractionCut` takes the first cut import (plan order) with named non-route symbols; `buildExtractionTemplate` bounds each definition by the next parsed symbol (Python: next unindented statement; JS/TS: bracket depth), copies it verbatim, and emits hunks with 3 context lines; `validateAiPatch` rejects AI diffs that touch files outside the graph.
- LLM key fallback: `Provider.fallback_key` from `<NAME>_API_KEY_FALLBACK`; `_call_with_key_fallback` retries a rate-limited call once with it (keys never appear in `agent_trace`).
- Path aliases: `parser._resolve_js_alias` (roots `_ALIAS_ROOTS`).
- Mobile: below `md` the Inspector section switches between `hidden` and a fixed `z-50` drawer; the same element is used at all widths so state is preserved.
- Hotspot chip: `topHotspot(graph)` in `graphAlgo.ts` runs the same blast-radius BFS for every file and picks the largest reach (direct + transitive), ties by risk score, direct count, code-point path.
- Contextual AI questions: `frontend/lib/questions.ts` holds fixed wording (`whatBreaksQuestion`, `breakCycleQuestion`), so repeats hit the answer cache and every name comes from the parsed graph. Submissions pass the just-selected file and its in-browser impact explicitly, since React state from the same click is not yet visible.
- Configuration: `backend/app/__init__.py` calls `load_dotenv()` before any submodule import, so `.env` values (including cache TTLs read at import time) apply. Empty `CORS_ORIGINS` falls back to `*`.
- Edge cards measure both endpoint nodes after layout and pick the first placement that does not cover either node.
- `frontend/app/error.tsx` is the render error boundary (Next 16 `retry` prop).
- Theme: "Midnight Lab" sets `html.midnight`, which mirrors the Tailwind v4 palette variables (50↔950 …) plus semantic SVG variables (`--ll-*`). The choice is stored in `localStorage` and applied by an inline head script before first paint.
- Return structured fallback responses rather than unhandled 500s when external services fail.

## 5. Deployment Targets
- **Backend:** Deploy FastAPI to **Railway** or **Render** (free tier). No Docker required for MVP; `requirements.txt` + `Procfile` is sufficient. Set `CORS_ORIGINS` to the Vercel domain; optional `GITHUB_TOKEN`, one LLM key, `*_MODEL` overrides.
- **Frontend:** Deploy Next.js to **Vercel** (free tier). Set `NEXT_PUBLIC_API_URL` to the live backend URL *before* building (inlined at build time).
- Both targets must be verified live (health check passes) before the demo is recorded.

## 6. Kiro Hooks (`.kiro/hooks/`)
All command hooks call `python .kiro/hooks/scripts/legacylens_checks.py <cmd>` (stdlib only, cross-shell).
| Hook | Trigger | Does |
|---|---|---|
| `post-edit-backend-check` | PostFileSave `backend/{app,tests}/*.py` | type-hint check (steering `tech.md`: "type hints everywhere") + pytest (live LLM test excluded); result recorded in the OS temp dir |
| `post-edit-frontend-check` | PostFileSave `frontend/{app,components,lib}/*.ts(x)` | `tsc --noEmit`; result recorded |
| `surface-failing-checks` | UserPromptSubmit | prints recorded failures (last 6 h) into the agent context; silent when green |
| `pre-push-release-gate` | PreToolUse (shell tools) | on `git push` only: blocks (exit 2) on secret patterns, committed `.env` files, any git-ignored file under `.kiro/`, a spec folder missing requirements/design/tasks, or git-ignored app source |
| `api-contract-sync` | PostFileSave `backend/app/models.py` | agent prompt: mirror changes in `frontend/lib/types.ts` and §2 |
Manual full gate: `python .kiro/hooks/scripts/legacylens_checks.py release` (repo rules + backend tests + frontend typecheck & build).

## 7. Correctness Properties (property-based tests)
Checked with Hypothesis in `backend/tests/test_properties.py` on random graphs and repos (cycles, self-loops, edges to files outside the analyzed set). Each property is compared with a brute-force reference.

| # | Property | Validates |
|---|---|---|
| 1 | For every file, direct dependents are exactly the importers of that file, and transitive dependents are exactly the other files that reach it; neither includes the target or a file outside the graph; the risk score follows the documented formula; symbol usage lists only names the dependent's edge carries | US-2 blast radius |
| 2 | `find_cycles` returns exactly the strongly connected components with more than one file (plus self-loops), each file in at most one cycle | US-2 cycle handling |
| 3 | `dependency_order` lists every file once, keeps each cycle in one step, and places every dependency in an earlier or the same step | §3 dependency-first refactoring order |
| 4 | `build_graph` emits only files it was given, no self-edges, and edge symbols that are defined in the target file | US-2 + steering "never fabricate" |
| 5 | Route matching is reflexive when a path has a literal segment, never matches different segment counts, and treats `{id}`/`<int:id>`/`:id`/`${…}` as wildcards | US-2 HTTP `calls` edges |
| 6 | Comment stripping keeps every newline (real line numbers) and every string literal | US-2 real line numbers |
| 7 | The in-browser blast radius (`graphAlgo.ts`) equals the engine's on random graphs | §4 instant first paint |
| 8 | `topHotspot` returns the file with the largest reach (ties: risk score, direct dependents, code-point path), or null when nothing has a dependent | graph-insights GI-1 |
| 9 | `cycleBreakPlan`: the single cuts are exactly the internal imports whose removal leaves no cycle; otherwise the cut set has at most 12 imports, `remainingCyclicFiles` equals a brute-force count, and the greedy only stops early when the loop is fully broken (so "Verified" vs "Partial plan" is honest) | graph-insights GI-4 |

Mutation check: breaking the BFS "known file" guard fails property 1; attaching undefined imported names to edges fails property 4; reversing the hotspot tie-break fails property 8; accepting a cut that leaves a two-file loop fails property 9 (dense 2–5 file graphs are generated so this case appears). Properties 7–9 run the real TypeScript through Node.
