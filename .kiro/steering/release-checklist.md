---
inclusion: manual
---

# Release & Demo Checklist

Pull in with `#release-checklist` before pushing to `main` or recording the demo.

## Before pushing

1. `python .kiro/hooks/scripts/legacylens_checks.py release`: repo rules (secrets, `.env`, whole `.kiro/` committed, each spec has requirements/design/tasks), backend type hints + tests, frontend typecheck + build. Set `LEGACYLENS_NODE` if Node is not on PATH.
2. If `backend/app/parser.py` or `backend/app/sample_data.py` changed: `cd backend && python -m app.export_sample`, and commit `frontend/lib/sample-graph.json`.
3. `cd frontend && npm run lint`.
4. If files were added, removed or changed: `python .kiro/hooks/scripts/codebase_doc.py` regenerates `docs/CODEBASE.md` (the repo tree, screenshots and every tracked file).
5. Small, focused commits. The `pre-push-release-gate` hook blocks the push on rule violations.

## After the deploy (Render backend, Vercel frontend)

1. `GET https://legacylens-blqx.onrender.com/health` returns `{"status":"ok"}` (the first call can take ~45 s on a cold free-tier instance).
2. `GET /api/status` shows `ai_available: true` and the intended model. Check that model works with the configured key before changing it: a 404 means the key cannot use that model.
3. On https://legacylens-eight.vercel.app: the sample loads at first paint; `Health 81 HEURISTIC` and `Top hotspot: auth.py` appear in the trace bar; clicking `backend/auth.py` shows 1 direct and 2 transitive dependents.
4. Ask one Archaeologist AI question: expect cited files and no "graph-only fallback" label. If it falls back, the key is rate-limited (add `GEMINI_API_KEY_FALLBACK` from a different Google Cloud project).
5. Load the `requests` preset, open Cycle Breaker → Generate Refactor Diff → Copy Patch; Export → Copy Mermaid diagram.
6. Below 768 px, the "Inspector & AI" button opens the drawer.

## Judging window

Judging runs Dec 16, 2026 – Jan 29, 2027. Keep the Render service, the Vercel project and the LLM key active and within quota for that whole period.
