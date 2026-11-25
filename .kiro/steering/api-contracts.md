---
inclusion: fileMatch
fileMatchPattern: ["backend/app/models.py", "backend/app/main.py", "frontend/lib/types.ts", "frontend/lib/api.ts"]
---

# API Contract Rules

Loaded only while editing the API surface. The `api-contract-sync` hook fires when `models.py` is saved; this file says what "in sync" means.

## Source of truth

`backend/app/models.py` defines every payload. `frontend/lib/types.ts` mirrors it field for field.

#[[file:backend/app/models.py]]

#[[file:frontend/lib/types.ts]]

## Rules

- A new response field is optional with a default (Pydantic) and optional in TypeScript (`field?:`). Older payloads and the bundled snapshot `frontend/lib/sample-graph.json` must still validate.
- Rename or remove a field only together with: `types.ts`, `design.md` §2 Data Contracts, and a re-export of the snapshot (`cd backend && python -m app.export_sample`, drift-tested by `tests/test_frontend_snapshot.py`).
- Request bodies posted by the browser are untrusted: keep the size caps (`MAX_POSTED_NODES`, `MAX_POSTED_EDGES`, question length) and let Pydantic return 422s.
- Never add a field that carries a secret or a raw provider error. `AskResponse.error` holds a readable message only.
- Endpoints stay REST/JSON under `/api/*`; `/health` and `/api/status` stay unauthenticated and cheap (the frontend polls them during cold starts).
