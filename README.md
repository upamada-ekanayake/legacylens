# LegacyLens

**A codebase archaeologist.** Point it at a public GitHub repo and it maps how files depend on each other, shows what breaks if you change one, and answers questions about the code by text or voice. Every answer is grounded in what the parser actually found.

Built for **Kiroween 2026, Frankenstein category**.

**Live demo:** https://legacylens-eight.vercel.app (no login; the sample loads instantly) · **Backend:** https://legacylens-blqx.onrender.com/health · **Video:** [YouTube link] · **License:** MIT

![Blast radius of backend/auth.py: one direct and two transitive dependents, with the Health 81 HEURISTIC badge and Top hotspot chip in the trace bar](docs/images/screenshots/01-blast-radius.png)

> Free-tier note: the backend sleeps when idle, so the first request can take about 45 s. The graph, blast radius and exports keep working from the bundled sample meanwhile.

## The problem

Engineers joining a team, inheriting a service or refactoring a shared module in an unfamiliar repository ask the same three questions:

1. How do these modules connect?
2. If I change this file, what else breaks?
3. Where do I start refactoring without making it worse?

Grep and IDE "find usages" answer these one symbol at a time and stop at the language boundary, so a TypeScript client calling a Python route is invisible. AI chat answers for the whole repo but can invent files and call chains, so its answers have to be checked by hand. LegacyLens answers for the whole repo in a few seconds from parsed code, and every claim points at a real file and line.

## What it does

- **Ingests a repo without cloning it.** It lists files with the GitHub Git Trees API (falling back to the Contents API), downloads bodies from `raw.githubusercontent.com`, and analyzes up to 50 `.py`/`.ts`/`.js`/`.mjs`/`.cjs` files (breadth-first, directory depth ≤ 4). Branch names with slashes (`/tree/feature/x`) are resolved. Files that fail to parse (e.g. Python 2 syntax) are listed in a warning instead of silently showing no symbols. Repeat analyses within 5 minutes are served from memory.
- **Parses real structure.**
  - Python: the `ast` module reads top-level functions, classes, constants and FastAPI/Flask routes.
  - JS/TS: comment-stripped source scanning reads exported declarations, imports, re-exports and `require`.
  - Every symbol keeps its real line number.
- **Links Python and TypeScript.** A frontend `fetch("/api/checkout", { method: "POST" })` is matched to the Python `@router.post("/checkout")` under `APIRouter(prefix="/api")`, which creates a cross-language `calls` edge.
- **Computes blast radius.** Clicking a file shows:
  - direct dependents (orange) and transitive dependents (yellow);
  - which of the file's symbols each dependent uses;
  - a risk score (a heuristic: 20 per direct + 10 per transitive dependent, capped at 100);
  - circular-dependency warnings.
- **Scores architecture health (heuristic).** A `Health NN HEURISTIC` badge beside the hotspot chip: 100 − 50 × (share of files in a cycle) − 35 × (average share of other files a change reaches) − 15 × (share of edges that are cross-language HTTP calls). Hover for the breakdown.
- **Exports a GitHub-native diagram.** "Copy Mermaid" (inspector export bar and Export menu) copies a fenced `flowchart LR`, grouped by top-level folder, with the current blast radius styled and circular imports drawn as `-.->|cycle|`.
- **Drafts the cycle-breaking patch.** "Generate Refactor Diff" in the Cycle Breaker asks the AI for a unified diff. The draft is shown only if every file it touches is in the parsed graph. Otherwise (or when the AI is offline) LegacyLens builds a deterministic template: it copies the used definitions, anything in the same file they depend on, and the import lines they need, all verbatim from the parsed source, into a new `*_contracts` / `*.contracts` module, re-exports them from the original file, and repoints the importer. On psf/requests the generated patch applies to the real repository with `git apply` and the package still imports and runs. `backend/tests/test_graph_features.py` checks the template with `git apply`, re-parses the result to confirm the loop is gone, and runs the Python output.
- **Resolves `@/` and `~/` path aliases** (Next.js, Vite, Nuxt) against the repo root, `src/`, `frontend/` and `frontend/src/`, preferring the importer's own project root; ambiguous matches stay external.
- **Works on phones.** Below 768 px the inspector and AI panel open as a slide-over drawer (floating "Inspector & AI" button, node taps, Ask AI); backdrop tap or Escape closes it.
- **Points at the riskiest file first.** A "Top hotspot" chip in the trace bar names the file whose change reaches the most other files in the parsed graph; one click traces it.
- **Bridges analysis and AI in one click.** "Ask AI about this file" (Blast Telemetry) and "Ask AI how to break cycle" (Cycle Breaker) switch to the Archaeologist tab and submit a fixed, graph-grounded question that names only parsed files, imports and symbols.
- **Shows the source.** Clicking a symbol, a "uses" chip or an AI citation opens a line-numbered source preview with the line highlighted.
- **Answers questions with three agents.** Architecture and Dependency agents read a fact sheet built from the parsed graph in parallel, then a Narrative agent writes the answer. Cited files are checked against the graph, so an invented path never appears as a link. A dependency-first refactoring order is computed from the graph and handed to the agents as a fact.
- **Keeps answering when the AI provider doesn't.** On a 429, quota, timeout or 5xx, `/api/ask` returns a deterministic answer built from the graph (blast radius with symbol usage, cycles, refactoring order), labeled "graph-only fallback". It's never cached, so the next question retries the LLM.
- **Interactive at first paint, even on a sleeping free-tier backend.**
  - The sample graph is bundled into the prerendered page. `backend/tests/test_frontend_snapshot.py` checks that this snapshot is exactly the parser's current output.
  - Clicking a file computes its blast radius in the browser in 0 ms, using the same algorithm as the engine (verified to match for every sample file), then confirms with `POST /api/impact` in the background.
  - 502/503/timeouts retry quietly behind a "Syncing engine…" pill instead of blocking the UI.
- **Simulates changes and breaks cycles.**
  - The What-if simulator shows which files reference a specific symbol or HTTP route, and which files import the file but never touch it.
  - The Cycle Breaker shows the loop path (A → B → … → A) and the imports whose removal breaks it, each verified by re-running cycle detection. It can also focus the cycle on the graph.
- **Shows the polyglot seams.**
  - "Cross-language bridges" highlights TS/JS → Python HTTP edges.
  - "Refactoring Waves (dependency-first)" groups files into dependency-first waves of parallel PRs, with each cycle as one step.
  - "Midnight Lab" switches to a dark theme with high contrast.
- **Finds and explains fast.**
  - Press `/` or `Ctrl+K` to search every file and parsed symbol, then jump straight to its blast radius and source line.
  - Hover or click a graph edge to see what it carries: imported symbols, cross-language HTTP routes, or a circular dependency.
- **Exports results.**
  - Copy a Markdown report for a pull request or issue.
  - Download SARIF 2.1.0 or a JSON manifest.
  - Use "Simulate Diff" to predict which files break for a given type of change.
- **Degrades gracefully.**
  - With no LLM key, everything except AI Q&A still works.
  - Text chat works in any browser; voice works where the Web Speech API is available.
  - The bundled sample works offline.
  - An error boundary (`frontend/app/error.tsx`) replaces a blank page with a retry if rendering ever fails.

## Scope and limits

LegacyLens reports what static analysis can see, and says so where it stops:

- **Languages:** `.py`, `.ts`/`.tsx`, `.js`/`.jsx`, `.mjs`/`.cjs`. Other files are skipped.
- **Size:** up to 50 source files per repository (breadth-first, directory depth ≤ 4). Bigger repositories show a truncation notice.
- **Static analysis:** imports built at runtime (computed `import()`, `importlib`, `getattr`) and namespace access the parser cannot match are not edges. The simulator says such access "cannot be ruled out" instead of calling a file safe.
- **Cross-language links:** a `fetch`/`axios` call with a literal path is matched to a FastAPI, Flask or Express route.
- **Type-only imports:** imports under `if TYPE_CHECKING:` count as dependencies, so a loop made only of them can remain after a refactor patch.
- **Source previews:** the first 400 lines of each file. Refactor templates are offered only for definitions inside that range.
- **Refactor patches:** a patch removes one import. When the Cycle Breaker needs several cuts, the panel says how many remain.
- **Scores:** the risk and health scores are heuristics with published formulas, labeled `HEURISTIC` in the UI.
- **AI answers:** when the provider is rate-limited or times out, you get an answer computed from the graph, labeled "graph-only fallback".

## The Frankenstein architecture

LegacyLens stitches together parts that weren't built to work together:

```
 GitHub Git Trees API ──┐            ┌── Python `ast`  (defs, classes, routes, alias.attr uses)
 GitHub Contents API ───┼─ ingest ───┤
 raw.githubusercontent ─┘   (cache)  └── JS/TS scanner (exports, imports, fetch/axios paths)
                                            │
                     cross-language route matching (TS fetch ⇄ FastAPI/Flask/Express)
                                            │
                  dependency graph · cycle detection (Tarjan) · blast radius · refactor order
                                            │
        ┌───────────────────────────────────┼─────────────────────────────┐
  FastAPI REST API            grounded fact sheet → 3 agents               SARIF / Markdown
        │                     (OpenAI | Anthropic | Gemini, answer cache)
  Next.js 16 workbench ── SVG graph · inspector · source preview · Web Speech voice I/O
```

| Path | Contents |
|---|---|
| `backend/app/parser.py` | Python and JS/TS analysis, route linking, source previews |
| `backend/app/github_fetcher.py` | Trees/Contents ingestion, limits, error messages, cache |
| `backend/app/graph_engine.py` | Cycles (iterative Tarjan), blast radius, symbol usage, dependency order |
| `backend/app/agent_engine.py` | Multi-provider LLM calls, grounding, answer cache |
| `backend/app/sample_data.py` | Bundled Python + TypeScript sample, parsed by the same parser |
| `frontend/components/` | Workbench, graph canvas, inspector, AI panel |

## Quickstart

You need Python 3.11+ and Node.js 20+.

```bash
# backend (http://127.0.0.1:8000)
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # Windows: copy .env.example .env, then add a key if you want AI Q&A
uvicorn app.main:app --reload --port 8000
```

```bash
# frontend (http://localhost:3000)
cd frontend
npm install
cp .env.example .env.local      # Windows: copy .env.example .env.local
npm run dev
```

The sample loads automatically. If you change the parser or the sample source, regenerate the bundled snapshot with `cd backend && python -m app.export_sample`; the drift test fails until you do. Click `backend/auth.py`, then try the **requests** or **ky** preset to analyze a real GitHub repo. Analyses can be shared as links: `http://localhost:3000/?repo=https://github.com/psf/requests`.

Run the checks:

```bash
cd backend && python -m pytest -v                       # 105 tests incl. 9 Hypothesis properties, plus 1 live LLM test that skips without a key
cd frontend && npm run build && npx tsc --noEmit
python .kiro/hooks/scripts/legacylens_checks.py release # secrets/repo rules + all of the above
```

## Environment variables

Everything is optional. Keys go in git-ignored `.env` files only.

| Variable | Where | Purpose |
|---|---|---|
| `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | `backend/.env` | One LLM provider for AI Q&A. If several are set, OpenAI wins, then Anthropic, then Gemini. |
| `GEMINI_MODEL` / `OPENAI_MODEL` / `ANTHROPIC_MODEL` | `backend/.env` | Override the default model (`gemini-2.5-flash`, `gpt-4o-mini`, `claude-3-5-haiku-latest`). New Gemini keys need a current model such as `gemini-3.5-flash`. |
| `GEMINI_API_KEY_FALLBACK` (or `OPENAI_`/`ANTHROPIC_API_KEY_FALLBACK`) | `backend/.env` | Optional second key for the same provider. A call that hits a 429/quota limit is retried once with it before the graph-only fallback. |
| `GITHUB_TOKEN` | `backend/.env` | Raises the GitHub limit from 60 to 5,000 requests/hour |
| `CORS_ORIGINS` | `backend/.env` | Comma-separated allowed frontend origins (default `*`) |
| `ANALYZE_CACHE_TTL_SECONDS` / `ASK_CACHE_TTL_SECONDS` | `backend/.env` | Cache lifetimes in seconds (default 300; 0 disables) |
| `NEXT_PUBLIC_API_URL` | `frontend/.env.local` | Backend URL. It is fixed at build time, so set it in Vercel before building. |

## Deployment

- **Backend:** Render or Railway, using `backend/requirements.txt` and `backend/Procfile`.
- **Frontend:** Vercel, with `NEXT_PUBLIC_API_URL` set to the backend URL.
- Set the backend's `CORS_ORIGINS` to the Vercel domain.

## How Kiro was used

Everything here was built in the Kiro IDE. These are the parts of `.kiro/` and what each one did for the project. The full write-up is in [`docs/devpost-submission.md`](docs/devpost-submission.md). [`docs/CODEBASE.md`](docs/CODEBASE.md) has the whole repository in one file: the tree, the screenshots and every tracked file's contents.

| Kiro feature | Where | What it did for this project |
|---|---|---|
| **Specs** | `.kiro/specs/legacylens-mvp/`, `graph-insights/`, `resilience-and-reach/` | Each spec has requirements → design → tasks. The acceptance criteria (sample < 2 s, impact < 3 s, exact error texts) are tested directly in `tests/test_e2e_verification.py`. A spec review found 10 ambiguities before any code was written. |
| **Steering (all 4 modes)** | `.kiro/steering/` | `product.md`, `tech.md` and `structure.md` are always included. `api-contracts.md` is fileMatch on the model files and embeds them with `#[[file:…]]`. `grounding-and-labels.md` is auto, loaded for scores, AI output or patches. `release-checklist.md` is manual. |
| **Hooks** | `.kiro/hooks/` + `scripts/legacylens_checks.py` | Type hints + pytest on every backend save, `tsc` on frontend saves, failing checks fed back into the next prompt, a pre-push gate (secrets, `.env`, ignored `.kiro/`, incomplete specs), and an API-contract reminder. |
| **Custom agent** | `.kiro/agents/grounding-auditor.md` | A read-only reviewer (writes denied, shell limited to git, pytest and the release check). It loads all steering files and audits a change for fabrication, missing heuristic labels and contract drift. |
| **MCP** | `.kiro/settings/mcp.json` | Filesystem and git servers for workspace and history access. They need `npx` and `uvx` on the PATH. |
| **Property-based tests** | `backend/tests/test_properties.py` | 9 Hypothesis properties checked against brute-force references, listed in `design.md` §7. Mutation checks confirm they fail on real bugs. |

The main steering rule, *never fabricate symbols, paths or call relationships*, is enforced in five places:
- the parser lists unresolved imports instead of guessing;
- the sample graph is real parser output (drift-tested);
- AI citations are filtered against the graph;
- AI patches are validated before display;
- a property test checks that `build_graph` only emits edges and symbols that exist.

The release gate caught a real bug: a template `.gitignore` rule (`lib/`) was hiding `frontend/lib/`.


## Screenshots

Taken from the live site (https://legacylens-eight.vercel.app) with the Render backend.

| | |
|---|---|
| **Blast radius**: `auth.py` traced, with the Health 81 HEURISTIC badge and the Top hotspot chip<br>![Blast radius of backend/auth.py](docs/images/screenshots/01-blast-radius.png) | **Midnight Lab + bridges**: the TS client → FastAPI route edge card<br>![Dark theme with the cross-language HTTP edge card pinned](docs/images/screenshots/02-midnight-bridges.png) |
| **What-if simulator**: change `require_session`'s signature<br>![What-if simulator showing BREAKS and RE-TEST verdicts](docs/images/screenshots/03-what-if-simulator.png) | **Archaeologist AI**: grounded answer with clickable citations<br>![AI answer citing parsed files and symbols](docs/images/screenshots/04-archaeologist-ai.png) |
| **Real repo**: psf/requests with the quick finder (`/` or Ctrl+K)<br>![psf/requests analyzed, quick finder searching for Session](docs/images/screenshots/05-requests-quick-finder.png) | **Cycle Breaker**: psf/requests' 8-file loop and the 9 imports to decouple<br>![Cycle Breaker on psf/requests](docs/images/screenshots/06-requests-cycle-breaker.png) |
| **Generate Refactor Diff**: a labeled template patch with Copy Patch<br>![Refactor diff panel on psf/requests](docs/images/screenshots/07-requests-refactor-diff.png) | **Exports**: Markdown report, Mermaid diagram, SARIF, JSON<br>![Export menu open](docs/images/screenshots/08-export-menu.png) |
| **Phone**: the graph fits at first paint<br>![LegacyLens on a 390 px phone](docs/images/screenshots/09-mobile.png) | **Phone drawer**: inspector and AI slide over the graph<br>![Inspector drawer on a phone](docs/images/screenshots/10-mobile-drawer.png) |
| **Phone, file selected**: trace bar, health badge and hotspot stay on screen<br>![Phone with backend/auth.py selected](docs/images/screenshots/11-mobile-selected.png) | |

## License

[MIT](LICENSE)
