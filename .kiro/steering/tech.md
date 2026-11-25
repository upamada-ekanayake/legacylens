---
inclusion: always
---

# Tech Stack & Conventions

## Repository Layout

- `backend/` — API, AST parsing, multi-agent orchestration.
- `frontend/` — web UI (diagram viewer + chat/voice console).
- `.kiro/` — steering, specs, hooks, agents and settings (version-controlled).

## Backend

- Language: Python (type hints everywhere). Enforced: the `post-edit-backend-check` hook fails on any unannotated function in `backend/app`, `backend/tests` or `.kiro/hooks/scripts`.
- API: REST/JSON; async request handling (FastAPI + httpx).
- Parsing: language-specific analysis with no native dependencies.
  - Python: the standard-library `ast` module.
  - JS/TS: a comment-stripping source scanner (strings and line numbers preserved).
  - Decision: tree-sitter was not adopted, so the backend stays pure Python and installs on free hosting with `pip install -r requirements.txt` alone. Anything the scanner cannot read is reported as external or unparsed, never guessed.
- Agents: orchestrator + specialised agents (architecture, dependency, narrative), grounded in a fact sheet built from the parsed graph.

## Frontend

- Diagram rendering from the backend's parsed model (never re-parse in the browser). The browser may run graph algorithms (blast radius, cycles, waves) over that parsed model; it never reads source code to discover structure.
- Chat panel: shows live progress (elapsed time, agent trace) and then one complete answer.
  - Decision: answers are not token-streamed, because citations are validated against the graph before display. A streamed answer could briefly show an unvalidated file path.

## Testing

- Unit and API tests with pytest; property-based tests with Hypothesis for graph and parser invariants (`backend/tests/test_properties.py`, listed in `.kiro/specs/legacylens-mvp/design.md` §7).
- A new graph algorithm needs a property test against a brute-force reference.

## Conventions

- No secrets in the repository; configuration via `.env` (ignored by git).
- Keep `.kiro/` committed — do not add it, or any folder inside it, to `.gitignore`.
- Small, focused commits with descriptive messages.
