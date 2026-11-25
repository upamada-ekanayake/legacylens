# LegacyLens MVP Implementation Tasks

- [x] **Task 1: Project & Kiro Foundation**
  - Create public GitHub repo with MIT license and `.kiro/steering/` files.
  - Enable Kiro powers and verify `.kiro/` is tracked in Git.

- [x] **Task 2: Spec Authoring & Refinement**
  - Finalize `requirements.md`, `design.md`, and `tasks.md` inside `.kiro/specs/legacylens-mvp/`.
  - Kept in sync with the implementation (Git Trees ingestion, symbol extraction, caching, hooks).

- [x] **Task 3: Backend Parser & Blast-Radius Engine (`backend/`)**
  - FastAPI project structure, Pydantic models, `requirements.txt`, `Procfile`.
  - Python `ast` / JS-TS source parser: imports, top-level symbols with real line numbers, HTTP route ↔ client call links, circular-import detection.
  - GitHub ingestion: Git Trees API with Contents API fallback, 50-file cap, directory depth 4, truncation notice, exact empty-repo message, 5-minute analysis cache.
  - Directed dependency / impact calculator with per-dependent symbol usage.
  - Bundled sample = real Python + TypeScript source parsed once per process (no network, < 2 s).
  - Tests: smoke tests (`pytest -k smoke`) plus end-to-end API, parser, ingestion and cache tests (`pytest -v`).

- [x] **Task 4: Multi-Agent Reasoning & API Endpoints**
  - `/health`, `/api/status`, `/api/analyze`, `/api/sample`, `/api/impact`, `/api/ask`.
  - Grounded fact sheet (files, symbols, edges with referenced symbols, cycles, blast radius); `referenced_nodes` validated against the graph.
  - No-key banner, empty-graph fallback, readable provider errors, 5-minute answer cache (successful answers only).

- [x] **Task 5: Frontend UI & Voice/Chat Experience (`frontend/`)**
  - Next.js workbench: command bar, auto-loaded sample, `?repo=` deep links, interactive graph, blast-radius inspector with parsed symbols / imports / symbol usage, cycle indicators.
  - Simulate Diff modal; Copy Markdown report, SARIF and JSON export.
  - Archaeologist AI panel (text-first), Web Speech voice input/output with calm "Voice unavailable" fallback.
  - Verified: `npm run build`, `tsc --noEmit`, ESLint, and a headless-browser pass (no header clipping at 1024–1920 px).

- [ ] **Task 6: Kiro Hooks, Polish, Demo & Submission**
  - [x] Add `.kiro/hooks/` automation: post-edit backend/frontend checks, failing-check surfacing, pre-push secret/repo gate, API-contract sync.
  - [x] Run security/secret checks (`python .kiro/hooks/scripts/legacylens_checks.py release`).
  - [x] Polish: source preview with symbol/citation line jumps, clickable AI citations, demo presets (sample, `psf/requests`, `sindresorhus/ky`), AI diagnostic chips, computed refactoring order, README.
  - [x] Live-verify a real `/api/ask` answer with the configured LLM key.
  - [x] Reliability: deterministic graph-grounded fallback on LLM 429/quota/timeout/5xx (never cached); quick finder (`/`, `Ctrl+K`); edge relationship cards; mutual-import edges no longer overlap.
  - [x] Instant first paint (bundled, drift-tested sample snapshot), optimistic in-browser blast radius with background engine sync and cold-start retries, What-if simulator (symbol/route + Cycle Breaker), cross-language bridges, refactoring waves, Midnight Lab theme.
  - [x] Judge audit: honesty fixes (simulator "no matched reference" caveat, partial cycle plans, heuristic risk label, cycle members listed as a set), parse-error warnings, `.mjs`/`.cjs`, slashed branches, posted-graph caps, `.env` loading, error boundary, in-browser/engine impact parity test; Top hotspot chip; "Ask AI about this file" and "Ask AI how to break cycle" actions; edge-card placement, Markdown nested emphasis, chat scroll-to-question; real-browser review at 1440x900 and 1280x800.
  - Later features have their own specs: `.kiro/specs/graph-insights/` and `.kiro/specs/resilience-and-reach/`.
  - [x] Stability + features: `GEMINI_API_KEY_FALLBACK` retry on 429, `@/` / `~/` alias resolution, mobile inspector drawer; architecture health badge (HEURISTIC), Copy Mermaid, Cycle Breaker "Generate Refactor Diff" with validated AI draft and `git apply`-tested deterministic template.
  - [x] Deploy backend to Render (https://legacylens-blqx.onrender.com): `/health` ok, `/api/status` reports gemini-3.5-flash, a live `/api/ask` answered with citations (no 404/429).
  - [x] Deploy frontend to Vercel (https://legacylens-eight.vercel.app): the prerendered page shows the sample graph and the `Health 81 HEURISTIC` badge.
  - [ ] Record < 3 min YouTube demo (script: `docs/demo-script.md`).
  - [x] Kiro write-up draft: `docs/devpost-submission.md` (specs, steering modes, hooks, custom agent, MCP, PBT, powers).
  - [ ] Publish the bonus blog post (must mention Kiroween 2026) and the `#KiroweenHackathon26` social post.
  - [ ] Submit on Devpost before the deadline.
