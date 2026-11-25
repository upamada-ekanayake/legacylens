---
inclusion: always
---

# Project Structure

```text
legacylens/
├── .kiro/
│   ├── steering/          # always: product, tech, structure · fileMatch: api-contracts · auto: grounding-and-labels · manual: release-checklist
│   ├── specs/             # one folder per feature: requirements.md → design.md → tasks.md
│   │   ├── legacylens-mvp/
│   │   ├── graph-insights/
│   │   └── resilience-and-reach/
│   ├── hooks/             # Kiro hooks + scripts/legacylens_checks.py
│   ├── agents/            # custom agents (grounding-auditor)
│   └── settings/          # mcp.json
├── backend/               # API, AST parsing, agent orchestration (app/, tests/)
├── frontend/              # web UI (app/, components/, lib/, scripts/)
├── docs/                  # hackathon submission material (no application code)
├── LICENSE
└── README.md
```

## Rules

- `.kiro/` is part of the deliverable and must stay in version control.
- New features get a spec folder under `.kiro/specs/<feature-name>/` with `requirements.md`, `design.md` and `tasks.md` (the release gate checks all three exist).
- Application code lives only in `backend/` or `frontend/`. `frontend/scripts/` holds Node entry points that tests use to run `frontend/lib` code.
