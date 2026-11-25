# Graph Insights — Tasks

- [x] **1. Top hotspot chip** (GI-1)
  - `topHotspot()` in `graphAlgo.ts`; `HotspotChip` in the trace bar; e2e: the chip names `auth.py` and selects it.
- [x] **2. What-if simulator** (GI-3)
  - Symbol/route change kinds and verdicts; "No matched reference" wording; e2e for BREAKS / RE-TEST / honest caveat.
- [x] **3. Cycle Breaker** (GI-4)
  - Shortest loop path, single cuts verified by SCC re-run, partial-plan status, focus mode, "Ask AI how to break cycle".
- [x] **4. Bridges and refactoring waves** (GI-7)
- [x] **5. Architecture health score** (GI-2)
  - `architectureHealth()` + `HEALTH_WEIGHTS`; `HealthBadge` with `HEURISTIC` label and breakdown tooltip; formula cross-checked in `test_graph_features.py`; the sample scores 81.
- [x] **6. Mermaid export** (GI-6)
  - `buildMermaid()`; "Copy Mermaid" in the inspector bar and Export menu; edge-count and class assertions in tests.
- [x] **7. Generate Refactor Diff** (GI-5)
  - `refactorDiff.ts` template + AI patch validation; `RefactorDiffPanel` with Copy Patch; `git apply` + re-parse + run tests for Python and TypeScript.
- [ ] **8. Live check on the deployed site**
  - On https://legacylens-eight.vercel.app: the health badge, Copy Mermaid, and Generate Refactor Diff on the `requests` preset (checklist: `#release-checklist`).
