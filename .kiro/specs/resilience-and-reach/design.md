# Resilience & Reach — Design

## LLM key fallback (RR-1)
- `agent_engine.Provider.fallback_key` is read from `<KEY_VAR>_FALLBACK`. Values that are empty, placeholders (`your…`, `changeme`, `<…>`) or equal to the primary key are ignored.
- `_call_with_key_fallback(provider, system, user, trace, agent)` wraps each of the three agent calls. Only `LLMError.rate_limited` (HTTP 429) triggers one retry with `dataclasses.replace(provider, api_key=fallback, fallback_key=None)`, so the retry can never loop.
- The trace records "primary … key rate-limited, retrying once with GEMINI_API_KEY_FALLBACK". It names the variable, never the value.
- Tests: `backend/tests/test_key_fallback.py` covers the default model, the retry on 429, both keys exhausted, no fallback key, 5xx not retried, and placeholder/duplicate keys ignored.

## Instant paint and cold starts (RR-2)
- `frontend/lib/sample-graph.json` is written by `python -m app.export_sample`. `tests/test_frontend_snapshot.py` fails on drift.
- `withWakeRetry` in `frontend/lib/api.ts` handles retry and back-off.
- `localBlastRadius` is tested against the engine for parity (`test_impact_parity.py`, property 7 in `test_properties.py`).

## Path aliases (RR-3)
- `parser._resolve_js` routes `@/` and `~/` specifiers to `_resolve_js_alias`, which tries each root in `_ALIAS_ROOTS = ("", "src/", "frontend/", "frontend/src/")` through `_match_js_file` (exact, extensions, `index.*`, `.js` → `.ts`).
- Choosing a match:
  - prefer the longest root that is an ancestor of the importer;
  - otherwise use the match if there is exactly one;
  - otherwise leave the import external.
- `..` segments and absolute rests are rejected.
- Tests: `backend/tests/test_path_aliases.py`.

## Mobile drawer (RR-5)
- The same `<section aria-label="Inspector">` is used at every width. Below `md` its class toggles between `hidden` and `fixed inset-y-0 right-0 z-50 w-[calc(100%-3rem)] max-w-[420px]`, which leaves a 3rem strip of backdrop to tap.
- `openDrawerOnMobile()` uses `matchMedia("(max-width: 767.98px)")`. It runs on node selection, Ask AI and the header "Ask AI" button.
- Escape closes the drawer unless a modal (`[aria-modal="true"]`) is open. Resizing to `md` closes it.

## Error boundary (RR-6)
- `frontend/app/error.tsx` uses the Next 16 `retry` prop. "Reload workbench" does a full `location.replace("/")`.
