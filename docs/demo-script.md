# Demo video script (target 2:45, hard limit under 3:00)

Judges may stop watching at 3:00. Record at 1440×900 on https://legacylens-eight.vercel.app.

Before recording:
- Open `/health` on Render so the backend is warm.
- Run one AI question so the answer cache is warm. If it shows "graph-only fallback", the key is rate-limited: either wait, or narrate it ("when the AI is rate-limited, the answer still comes from the graph and says so").
- Use only your own voice or royalty-free music (the rules forbid unlicensed third-party music or trademarks).

| Time | Show on screen | Say (roughly) |
|---|---|---|
| 0:00–0:15 | The app loading straight into the sample graph | "You just inherited a Python and TypeScript codebase. Find-usages shows one symbol at a time, and AI chat can invent files. LegacyLens maps the whole repo from parsed code in seconds, so every answer points at a real file." |
| 0:15–0:35 | Point at the trace bar: `Health 81 HEURISTIC`, hover the breakdown; click `Top hotspot: auth.py` | "It parses Python with the AST and TypeScript with a scanner, links them into one graph, and points you at the riskiest file. The health score is a heuristic and says so, with its formula on hover." |
| 0:35–0:55 | `routes.py` (orange) and the two frontend files (yellow); the "uses AuthError, require_session" chips | "Click a file: orange files break directly, yellow ones need re-testing. And it shows exactly which symbols they use." |
| 0:55–1:10 | Toggle "1 bridge"; hover the violet edge card showing `POST /api/checkout` | "This is the Frankenstein part. A TypeScript fetch call is matched to the Python FastAPI route it hits, so one graph crosses the language boundary." |
| 1:10–1:30 | Simulate Diff → `require_session` → Change signature | "The What-if simulator predicts what breaks for a specific change, and it is honest when it can't be sure." |
| 1:30–2:05 | Preset `requests` → "1 cycle" → Cycle breaker → Generate Refactor Diff → Copy Patch | "On a real repo, psf/requests, it finds an 8-file import cycle, verifies which imports to cut, and for the first cut generates a git patch that moves the shared code, with the imports it needs, into a contracts module. That patch applies to the real requests repo with git apply." |
| 2:05–2:25 | "Ask AI about this file" → answer with clickable citations; click one | "Three AI agents answer from the parsed graph only. Every cited file is checked against the graph, and if the AI is rate-limited you still get a labeled answer computed from the graph." |
| 2:25–2:35 | Export → Copy Mermaid → paste into a GitHub PR preview | "Copy Mermaid pastes the dependency map straight into a pull request." |
| 2:35–2:50 | Kiro IDE: `.kiro/specs`, steering front matter, the hooks panel, a hook output in chat | "Built with Kiro: three specs, six steering files across all four inclusion modes, five hooks that type-check, test and gate every push, a custom grounding-auditor agent, and property-based tests." |
| 2:50–2:58 | Logo + URL | "LegacyLens. Legacy code, without the archaeology dig." |

Tips from the judging guide:
- Show the app working end to end first.
- Name the problem and the audience in the first 15 seconds.
- Keep the Kiro section short but concrete: show the files, not slides.
