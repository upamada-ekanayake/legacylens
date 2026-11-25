# Graph Insights — Design

All graph-insight features are pure functions over the parsed `GraphPayload` (contracts: `.kiro/specs/legacylens-mvp/design.md` §2). They run in the browser so they respond instantly and keep working while a free-tier backend is asleep. They never read source to discover structure; `source_preview` is used only to copy definitions into a template.

## Modules

| Module | Responsibility | Requirement |
|---|---|---|
| `frontend/lib/graphAlgo.ts` | `localBlastRadius` (exact port of `graph_engine.compute_blast_radius`), `topHotspot`, `architectureHealth` + `HEALTH_WEIGHTS`, `cyclePath`, `cycleBreakPlan`, `symbolImpact`, `bridgeEdges`, `refactoringWaves` | GI-1, GI-2, GI-3, GI-4, GI-7 |
| `frontend/lib/refactorDiff.ts` | `pickExtractionCut`, `contractsPath`, `buildExtractionTemplate`, `validateAiPatch` | GI-5 |
| `frontend/lib/mermaid.ts` | `buildMermaid` (no runtime imports, so Node can run it directly) | GI-6 |
| `frontend/lib/questions.ts` | Fixed question wording (`whatBreaksQuestion`, `breakCycleQuestion`, `refactorDiffQuestion`), so repeats hit the backend answer cache | GI-4, GI-5 |
| `frontend/components/GraphCanvas.tsx` | `HotspotChip`, `HealthBadge` in the trace bar | GI-1, GI-2 |
| `frontend/components/SimulateDiffModal.tsx` | Symbol/route tab, Cycle Breaker, `RefactorDiffPanel` | GI-3, GI-4, GI-5 |

## Key decisions

- **Health weights (50/35/15):** cycles weigh most because they block independent refactoring. Blast spread is next. Bridges weigh least because cross-language calls are often intentional. The weights are a heuristic, shown in the UI and fixed in `HEALTH_WEIGHTS`.
- **Rounding:** `Math.round` (half up). The Python cross-check uses `floor(x + 0.5)`, because Python's `round` would give 80 for the sample's exact 80.5.
- **Definition bounds for the template:**
  - A definition ends before the next parsed top-level symbol.
  - Python: it also ends at the first unindented statement, and leading decorators are included.
  - JS/TS: it ends when bracket depth returns to zero, or at a line ending in `;`.
  - Trailing blank lines and comments are trimmed.
  - If a definition runs past the analyzed preview, no template is made.
- **Re-exports:** the original file re-imports the moved names, so other importers keep working. Python uses a relative `from .x_contracts import …` inside packages. TS uses `export { … } from` and `export type { … } from` for interfaces and types.
- **Importer rewrite:** only a module specifier that is relative (`./`, `../`) or an `@/` / `~/` alias is rewritten. Package imports are never touched.
- **AI patch validation:** the first ```` ```diff ```` / ```` ```patch ```` block must contain a hunk, and every `---`/`+++` path must be in the graph or be the proposed contracts file.
- **Mermaid ids:** `n0…` in code-point order of file ids, so the same graph always gives the same text.

## Verification

- `backend/tests/test_graph_features.py` runs the TypeScript modules through Node type stripping (`frontend/scripts/graph-features.mjs`):
  - it applies the template with `git apply` and re-parses the result to confirm the loop is gone;
  - it runs the Python result;
  - it rejects AI diffs that touch unparsed files;
  - it checks the Mermaid edges against the graph;
  - it checks the health score against an independent Python implementation of the formula.
- `backend/tests/test_impact_parity.py` and property 7 in `test_properties.py` check that `localBlastRadius` equals the engine.
- The Playwright e2e suite (run locally) covers the UI flows: the badge tooltip text, copied Mermaid, the refactor panel states (template, AI draft, rejected AI diff) and Copy Patch.
