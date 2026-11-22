# LegacyLens MVP Requirements

## 1. Problem Overview
Developers onboarding onto unfamiliar or legacy repositories struggle to understand how modules connect, which files break when a change is made, and how architectural flows work end-to-end. LegacyLens combines code parsing, dependency/blast-radius analysis, multi-agent reasoning, interactive architecture diagrams, and chat/voice Q&A.

## 2. User Stories & Acceptance Criteria

### US-1: Repository / Codebase Ingestion
- **As a** developer, **I want to** provide a public GitHub repository URL (or load a built-in sample) **so that** I can analyze a codebase quickly and reliably.
- **Acceptance Criteria:**
  - Accepts a valid public GitHub repository URL (with or without `https://`, `.git`, or a `/tree/<branch>` suffix) and fetches supported source files (`.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`; slashed branch names resolved) via the **GitHub Git Trees API** (`/git/trees/{ref}?recursive=1`), falling back to the **Contents API** if the Trees API is unavailable (no `git clone`). Caps ingestion at **50 source files**; if more exist, the first 50 (breadth-first) are used and a notice is shown.
  - Directory traversal depth is capped at **4** (root = 0), and ingestion is capped at **50 files**, to prevent runaway graphs on large repos.
  - Returns a parsed graph within **10 seconds** for repos at or under 50 supported files. Re-analyzing the same repo within **5 minutes** is served from an in-memory cache with no GitHub calls, and the UI marks it as cached.
  - The bundled Python + TypeScript sample **loads automatically on first visit** (unless a `?repo=` link is opened) and via the **"Load Sample"** button, with no network call, completing in **under 2 seconds**. Its graph comes from running the real parser over bundled source files.
  - Rejects invalid, private, or unreachable URLs with a clear, actionable error message.
  - If the fetched repo contains **no supported source files**, displays: *"No supported source files found (.py, .ts, .js). Try the sample project."*

### US-2: Dependency Graph & Change Impact ("Blast Radius")
- **As a** developer, **I want to** inspect module/symbol relationships and see which components are affected if a specific file or symbol changes **so that** I can assess risk before editing code.
- **Acceptance Criteria:**
  - Builds a directed dependency graph of files, functions/classes, and imports/references.
  - Clicking a graph node sends `target_id` to `POST /api/impact`; the response renders within **3 seconds**, highlighting **direct dependents in orange** and **transitive dependents in yellow**.
  - Circular imports are handled without infinite loops; cycles are rendered with a **visual cycle indicator** (e.g. a dashed self-loop or badge on the node).
  - For the selected file the inspector lists its **parsed top-level symbols** (functions, classes, constants, TS interfaces/types/enums, HTTP routes) with real source line numbers, its in-repo and external imports, and **which of its symbols each direct dependent references**. Symbol references are only shown when the name is actually defined in the target file. Line counts, blame or call-site metrics that are not read from source are never shown.
  - A frontend `fetch`/`axios` call whose literal path matches a Python (FastAPI/Flask) or Express route defined in another file creates a `calls` edge labeled with the route (e.g. `POST /api/checkout`).
  - **Copy Markdown report** copies a PR/issue-ready blast-radius summary (risk score, direct dependents with referenced symbols, transitive dependents, cycles, review checklist) alongside SARIF and JSON export.
  - Clearly distinguishes observed code links from AI-inferred explanations. The risk score is labeled a heuristic (20 per direct + 10 per transitive dependent, capped at 100).
  - When a codebase loads, a **"Top hotspot: <file>"** chip names the file whose change reaches the most files (direct + transitive; ties by risk score, direct count, path); clicking it traces that file. No chip is shown when nothing depends on anything.
  - An **architecture health** badge (0–100, labeled `HEURISTIC`) sits beside the hotspot chip: 100 − 50·cycleRatio − 35·avgBlastRatio − 15·bridgeRatio, rounded half up, with a hover breakdown of each input.
  - **Copy Mermaid** copies a fenced `flowchart LR` of the parsed graph grouped by top-level folder, styling the active blast radius and drawing cycle edges as `-.->|cycle|` (at most 500 edges, cycle edges first, with a note when capped).
  - JS/TS `@/` and `~/` aliases resolve against `""`, `src/`, `frontend/`, `frontend/src/` (file, extension or `index.*`); the importer's own project root wins, and ambiguous matches stay external.
  - Files that cannot be parsed are listed in a warning with the reason; they are never shown as "no symbols" silently.

### US-3: Interactive Architecture Diagram
- **As a** developer, **I want to** view an interactive visual diagram of the codebase architecture **so that** I can navigate components and trace execution paths visually.
- **Acceptance Criteria:**
  - Renders nodes and edges cleanly with node selection and impact highlighting.
  - Updates dynamically when a new codebase or target module is analyzed.

### US-4: Multi-Agent Codebase Q&A (Chat & Voice)
- **As a** developer, **I want to** ask architectural and impact questions via text chat or voice **so that** I get grounded answers referencing real files and symbols.
- **Acceptance Criteria:**
  - **Text chat is the primary path.** The Q&A panel is fully functional without any microphone or audio access.
  - Voice input uses the **browser Web Speech API** (no backend dependency); voice output uses **browser speech synthesis**. If the browser does not support either, the UI shows a "Voice unavailable" label — this is a non-failure state, not an error.
  - Answers cite specific file paths and symbols from the analyzed codebase.
  - If no LLM API key is configured, the Q&A panel displays a **persistent banner**: *"AI Q&A unavailable — no API key configured."* Graph analysis and blast-radius features remain fully functional in this state.
  - LLM errors or timeouts during a query return a user-readable error message; they do not crash the UI.
  - **Generate Refactor Diff** (Cycle Breaker) shows a unified diff with **Copy Patch**. An AI draft is shown only if every touched file is parsed (or is the proposed contracts file); otherwise, or when the AI is offline, a deterministic template built from the verbatim source preview is shown and labeled as such.
  - With `GEMINI_API_KEY_FALLBACK` set, a 429/quota error on the primary key is retried once with the fallback key before the deterministic fallback.
  - Below 768 px the inspector and AI panel are a slide-over drawer (floating button, auto-open on node tap / Ask AI, backdrop tap and Escape close).
  - **"Ask AI about this file"** (Blast Telemetry) and **"Ask AI how to break cycle"** (Cycle Breaker) switch to the Archaeologist AI tab and submit immediately. Questions use fixed wording built only from parsed file paths, imports and symbols (the cycle question includes the loop path and the cuts verified by cycle detection). Chat history is cleared when a different codebase loads, and late answers for a previous codebase are dropped.

## 3. Non-Functional & Hackathon Constraints
- Must keep `.kiro/` committed in the public GitHub repository (never in `.gitignore`).
- Must avoid hardcoding secrets or API keys in source files or commits (enforced by the `pre-push-release-gate` Kiro hook).
- Header and toolbar controls never wrap or clip at desktop/laptop widths from 1024 to 1920 px.
- Must run cleanly in local development and be deployable for live demo access.
- **Deployment targets:** FastAPI backend on **Railway or Render** (free tier, no Docker required for MVP); Next.js frontend on **Vercel**. Both must be verified live before the demo recording.