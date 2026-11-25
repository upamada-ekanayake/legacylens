# Resilience & Reach — Requirements

Feature spec for making LegacyLens dependable during live judging and usable on more repos and devices. Builds on `.kiro/specs/legacylens-mvp/` (US-1 ingestion, US-4 Q&A).

## RR-1: AI keeps answering under rate limits
- On an LLM 429/quota error, `/api/ask` retries the call once with `<PROVIDER>_API_KEY_FALLBACK` (e.g. `GEMINI_API_KEY_FALLBACK`) when it is set to a different, non-placeholder key.
- Timeouts, network errors and 5xx do not use the fallback key. They go straight to the deterministic fallback.
- If the fallback key is also rate-limited, the deterministic, graph-grounded answer is returned (labeled "graph-only fallback", never cached).
- API keys never appear in `agent_trace`, responses or logs.
- The default Gemini model is `gemini-2.5-flash`. `GEMINI_MODEL` overrides it for keys that need a different model. A model the key cannot use returns a readable configuration error (not a fallback).

## RR-2: Interactive at first paint, even while the backend sleeps
- The bundled sample graph is in the prerendered HTML. The graph and blast radius work before the backend responds.
- The browser computes blast radius instantly with the same algorithm as the engine, then confirms with `POST /api/impact`. The two results are identical for every file.
- 502/503/504/network errors retry with back-off (about 45 s, a free-tier cold start) behind a "Syncing engine…" pill instead of an error.

## RR-3: Monorepo and framework imports connect
- JS/TS imports starting with `@/` or `~/` resolve against the repo root, `src/`, `frontend/` and `frontend/src/` (file, extension or `index.*`).
- If several roots match, the importer's own project root wins. If two unrelated roots match, the import stays external (listed, never guessed).
- `.mjs`/`.cjs` files are analyzed. Branch names with slashes (`/tree/feature/x`) resolve.

## RR-4: Honest partial analysis
- Files that fail to parse (e.g. Python 2 syntax) are listed in a warning with the reason. Nodes carry `parse_error`.
- Posted graphs are capped at 500 nodes / 10,000 edges (422 above that).

## RR-5: Mobile
- Below 768 px the inspector and AI panel open as a slide-over drawer:
  - a floating "Inspector & AI" button opens it;
  - tapping a node or using an Ask AI action opens it automatically;
  - a backdrop tap or Escape closes it.
- At 768 px and above the panel is a column and the button is hidden. Selection and chat state are the same at every width.

## RR-6: Never a blank page
- An error boundary (`frontend/app/error.tsx`) shows the error with "Try again" and "Reload workbench".
