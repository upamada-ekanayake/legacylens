# LegacyLens: Devpost submission draft

Copy each section into the matching Devpost field. Items in **[brackets]** need your input before submitting.

- **Category:** Frankenstein
- **Bonus prizes:** Best Demo (automatic), Bonus Blog Prize **[blog URL]**, Social Blitz **[post URL]**. Add Best Student Project only if you qualify **[school, year, degree, student email]**.
- **Live app:** https://legacylens-eight.vercel.app (no login needed; the sample loads on first visit)
- **Backend:** https://legacylens-blqx.onrender.com (free tier: the first request after idle can take ~45 s; the UI keeps working from the bundled sample meanwhile)
- **Code:** https://github.com/upamada-ekanayake/legacylens (MIT, `.kiro/` committed)
- **Video:** **[YouTube URL, public, under 3 minutes]**

---

## Elevator pitch (one line)

A codebase archaeologist that stitches the Python AST, a TypeScript scanner, GitHub's Git Trees API and three AI agents into one map of what breaks when you change a file, with every claim grounded in parsed code.

## Inspiration

Every developer who joins a legacy project asks the same questions: how do these modules connect, what breaks if I touch this file, and where do I start refactoring without making it worse? "Find usages" answers one symbol at a time. AI chat answers confidently and sometimes invents files that don't exist. We wanted answers for the whole repo in seconds, with every claim pointing at a real file and line.

## What it does

Paste a public GitHub URL (or use the bundled Python + TypeScript sample, which loads instantly).

- **Maps the repo without cloning it.**
  - The Git Trees API lists files and `raw.githubusercontent.com` serves their bodies.
  - The Python `ast` module and a TypeScript/JavaScript scanner read imports, symbols and routes, each with its real line number.
  - `@/` and `~/` path aliases resolve, so Next.js and Vite projects connect instead of showing isolated islands.
- **Links the two languages.** A TypeScript `fetch("/api/checkout", {method: "POST"})` is matched to the FastAPI route `@router.post("/checkout")`. That is the Frankenstein seam: one graph across Python and TypeScript.
- **Blast radius.** Click a file to see its direct dependents (orange) and transitive dependents (yellow), and which of its symbols each one uses. The browser computes this instantly with the same algorithm as the backend, and it is tested to give the same result.
- **Top hotspot + Architecture Health.** The trace bar names the riskiest file and shows `Health 81 HEURISTIC`. That score combines cycle participation, blast-radius spread and cross-language bridge density with a published formula; hover for the breakdown.
- **What-if simulator.** Pick a symbol or HTTP route and a kind of change. Each file gets a verdict: BREAKS (references it), RE-TEST (transitive) or WATCH. When an importer has no matched reference, the simulator says that dynamic access cannot be ruled out; it never calls a file "safe".
- **Cycle Breaker + Generate Refactor Diff.**
  - The Cycle Breaker shows the loop path and the imports whose removal breaks it, each verified by re-running cycle detection.
  - "Generate Refactor Diff" produces a unified `git diff` that moves the shared definitions into a new `*_contracts` module, plus a Copy Patch button.
  - AI drafts are shown only if every file they touch is in the parsed graph. Otherwise a deterministic template copies the definitions verbatim from source.
  - The template also carries the imports and same-file constants the moved code needs. Tests apply it with `git apply`, re-parse the result to confirm the cycle is gone, and run the Python output. On the real psf/requests repository the generated patch applies cleanly and the package still imports and runs.
- **GitHub-native Mermaid export.** Copy Mermaid pastes a folder-grouped `flowchart LR` into a PR description, with the blast radius highlighted and cycles drawn as `-.->|cycle|`.
- **Archaeologist AI (chat + voice).**
  - Architecture and Dependency agents read a fact sheet built from the parsed graph, then a Narrative agent writes the answer.
  - Citations are checked against the graph, so an invented path never becomes a link.
  - On a rate limit it retries with a second key, then falls back to a labeled answer computed from the graph alone.
  - Voice uses the browser Web Speech API.
- **Exports and polish.** Exports include a Markdown PR report, SARIF 2.1.0 and a JSON manifest. The workbench also has `/` quick search, a Midnight Lab dark theme, a mobile drawer and an error boundary.

## How we built it

- **Backend:** FastAPI + httpx (async), Pydantic contracts, iterative Tarjan cycle detection, TTL/LRU caches, and multi-provider LLM calls (Gemini, OpenAI or Anthropic), deployed on Render.
- **Frontend:** Next.js 16 + React 19 with a hand-built SVG graph (no graph library), deployed on Vercel. The sample graph is prerendered, so the page is interactive before the backend wakes.
- **Kiro:** see the next section. Kiro planned the build from specs, wrote most of the code, and checked every edit with hooks.

## How we used Kiro

**Kiro surfaces.** We built everything in the Kiro IDE: Vibe sessions for exploration, a spec-driven flow for features, Autopilot for implementation, and sub-agents for independent review. **[Add here if you also tried Kiro CLI, Web or Crew, and how they differed.]**

**Spec-driven development.** There are three specs in `.kiro/specs/`, each with `requirements.md`, `design.md` and `tasks.md`:
- **`legacylens-mvp`:** user stories with measurable acceptance criteria. Examples: the sample loads in under 2 s, impact renders in under 3 s, and the exact empty-repo message and no-key banner text are fixed. We had Kiro review the spec against the steering rules before any code existed. It found 10 ambiguities, such as the file cap, traversal depth and voice fallback, and we fixed those first. `backend/tests/test_e2e_verification.py` tests the acceptance criteria word for word.
- **`graph-insights`** (hotspot, health score, simulator, Cycle Breaker, refactor diff, Mermaid) and **`resilience-and-reach`** (key fallback, aliases, mobile, cold starts): each feature started as numbered requirements (GI-1…7, RR-1…6) that the design and tests refer back to.
- Compared with vibe coding: the spec kept the AI honest about scope, and acceptance criteria became tests instead of opinions.

**Steering.** The six files in `.kiro/steering/` use every inclusion mode:
- `product.md` (always): "Never fabricate symbol names, file paths, or call relationships." This one rule shaped the architecture. The parser lists unresolved imports instead of guessing, the sample graph comes from real source, AI citations are filtered against the graph, and AI patches are validated before display.
- `tech.md` and `structure.md` (always): the stack, layout and conventions, including "type hints everywhere", which a hook now enforces.
- `api-contracts.md` (fileMatch on `models.py`/`types.ts`): it embeds both contract files with `#[[file:…]]`, so Kiro sees the live schemas whenever it edits the API.
- `grounding-and-labels.md` (auto): it loads when a request involves scores, AI output or generated code. It is why the health score carries a `HEURISTIC` label and the simulator says "no matched reference" instead of "safe".
- `release-checklist.md` (manual, `#release-checklist`): pre-push and post-deploy steps.

The strategy that made the biggest difference was turning each steering rule into something checkable: a hook, a test or a label.

**Agent hooks.** Five hooks in `.kiro/hooks/` call one cross-platform script, `scripts/legacylens_checks.py`:

| Hook | Trigger | What it automates |
|---|---|---|
| `post-edit-backend-check` | PostFileSave on backend `.py` | Type-hint check (enforcing the steering rule) + pytest |
| `post-edit-frontend-check` | PostFileSave on frontend `.ts/.tsx` | `tsc --noEmit` |
| `surface-failing-checks` | UserPromptSubmit | Puts any failing check into Kiro's context on the next prompt, so the agent fixes it before continuing |
| `pre-push-release-gate` | PreToolUse on shell tools | On `git push` only: blocks on leaked keys, committed `.env`, any git-ignored file under `.kiro/`, or a spec missing requirements/design/tasks |
| `api-contract-sync` | PostFileSave on `models.py` | Prompts Kiro to mirror the change in `types.ts` and the design doc |

The release gate caught a real bug: a template `.gitignore` rule (`lib/`) was silently hiding `frontend/lib/`, so the deployed app would have been missing its source. The surface-failing-checks hook created a tight loop: a failing test from one edit appeared in Kiro's context on the very next prompt.

**Custom agent.** `.kiro/agents/grounding-auditor.md` is a read-only reviewer. File writes are denied, and shell is limited to `git diff/log/status`, pytest and the release script. It loads every steering file as a resource and checks a change for fabrication, missing heuristic labels, overclaiming wording, unvalidated AI output and contract drift. During the judge-style audit we also ran parallel sub-agents for a backend+`.kiro` review and a frontend review. They found issues such as the risk score not being labeled a heuristic and the simulator saying "Safe for this change".

**MCP.** `.kiro/settings/mcp.json` configures the filesystem and git MCP servers. Kiro could read repository history and the working tree through them, which helped when tracing regressions across commits. **[Add the powers' MCP servers you actually used, e.g. Context7 for Next.js 16 / FastAPI docs.]**

**Property-based testing.** `backend/tests/test_properties.py` checks nine Hypothesis properties against brute-force references on random graphs (cycles, self-loops, edges to files outside the repo). They cover blast radius = reachability, cycles = strongly connected components, dependency order, "the parser never fabricates files or symbols", route matching, comment stripping that keeps line numbers, browser/engine parity, the top-hotspot choice, and the Cycle Breaker plan (so "Verified" vs "Partial plan" is honest). We confirmed the properties have teeth with mutation checks: breaking the BFS "known file" guard, or letting the parser attach undefined imported names to edges, each makes a property fail immediately with a minimal counterexample. The first mutation check of the Cycle Breaker property passed when it should have failed, because random graphs rarely contain nested loops, so we added a generator for dense 2–5 file graphs; now it catches the bug.

**Kiro powers.** **[List the powers you actually used, e.g. Context7 for up-to-date Next.js 16 docs, since Next 16 changed APIs we would otherwise have guessed at.]**

**What surprised us.** **[Your own words. One real example: Kiro's frontend audit noticed that the simulator's "Safe for this change" contradicted our own steering rule, and rewrote it as "No matched reference … dynamic access cannot be ruled out".]**

## Challenges we ran into

- **Text that looks like code.** An `import` written inside a TypeScript template literal created a dependency that does not exist. The scanner now skips anything inside a string, and a regression test covers it.

- **Cross-language links without false positives.** Route matching needs a matching method and at least one literal path segment, so `/{id}` never matches everything.
- **Demo resilience on free hosting.** The prerendered sample, optimistic in-browser analysis and cold-start retries keep the app usable while the backend wakes.
- **LLM quotas during judging.** We added a second-key retry and a deterministic, graph-only fallback that is clearly labeled and never cached.
- **Safe generated patches.** AI diffs are validated against the graph, and the fallback template copies source verbatim. Tests apply it with `git apply`.

## Accomplishments we're proud of

- No fabricated relationship anywhere in the product. This is enforced by tests, including a property test, rather than just promised.
- 105 backend tests (9 of them property-based), run by the release gate before every push.
- A refactor patch that applies with `git apply`, breaks a real cycle and still runs.

## What we learned

Writing a spec first, and turning steering rules into hooks, made the AI faster, not slower. Kiro spent its effort on the right problem and caught its own mistakes on the next prompt.

## What's next

- Go, Java and C# parsers.
- Repos with more than 50 files, analyzed incrementally.
- A GitHub App that posts the blast radius and Mermaid diagram on every pull request.

## Built with

python, fastapi, pydantic, httpx, hypothesis, pytest, typescript, next.js, react, tailwind-css, gemini, web-speech-api, github-api, mermaid, render, vercel, kiro

## Pre-existing code disclosure

Built from scratch during the submission period (repo created Nov 19, 2026). We used standard open-source frameworks and libraries (FastAPI, Next.js, React, Tailwind CSS, Hypothesis). The analyzed demo repositories (`psf/requests`, `sindresorhus/ky`) are public open-source projects, fetched live and not included in this repo.
