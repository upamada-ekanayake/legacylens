# Resilience & Reach — Tasks

- [x] **1. Instant first paint + optimistic blast radius + cold-start retry** (RR-2)
- [x] **2. Parse-error warnings, `.mjs`/`.cjs`, slashed branches, posted-graph caps** (RR-3, RR-4)
- [x] **3. Error boundary** (RR-6)
- [x] **4. `GEMINI_API_KEY_FALLBACK` retry on 429** (RR-1)
  - Plus `test_key_fallback.py` (6 tests). Verified live: Render `/api/ask` answered with gemini-3.5-flash (no 404/429).
- [x] **5. `@/` and `~/` alias resolution** (RR-3)
  - Plus `test_path_aliases.py` (6 tests).
- [x] **6. Mobile inspector drawer** (RR-5)
  - Plus e2e checks at 390×844 and 1280×800.
- [ ] **7. Second LLM key on Render**
  - Add `GEMINI_API_KEY_FALLBACK` from a different Google Cloud project (keys in one project share a quota).
