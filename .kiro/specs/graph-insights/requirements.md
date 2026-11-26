# Graph Insights — Requirements

Feature spec for the analysis features added after the MVP. They turn the parsed dependency graph into decisions a developer can act on. Builds on `.kiro/specs/legacylens-mvp/` (US-2 blast radius, US-3 diagram).

Every requirement follows the steering rules in `product.md` (never fabricate) and `grounding-and-labels.md` (label heuristics, validate AI output, deterministic fallbacks).

## GI-1: Top hotspot
**As a** developer opening an unfamiliar repo, **I want** the riskiest file pointed out immediately **so that** I know where to look first.
- When a graph loads, a `Top hotspot: <file>` chip appears in the trace bar for the file whose change reaches the most other files (direct + transitive).
- Ties are broken by risk score, then direct dependents, then code-point path order. The result is deterministic.
- The chip is hidden when no file has any dependent.
- Clicking the chip selects that file and shows its blast radius.

## GI-2: Architecture health score
**As a** tech lead, **I want** one comparable number for how tangled a codebase is **so that** I can track it across repos and refactors.
- A `Health NN` badge with a `HEURISTIC` label sits beside the hotspot chip.
- Score = 100 − 50 × cycleRatio − 35 × avgBlastRatio − 15 × bridgeRatio, rounded half up and clamped to 0–100, where:
  - cycleRatio = files in a circular dependency / all files;
  - avgBlastRatio = the average over files of (files a change reaches) / (other files);
  - bridgeRatio = cross-language HTTP `calls` edges / all edges.
- Hovering or focusing the badge shows each input, its share and the points it subtracts.
- The bundled sample scores 81.

## GI-3: What-if simulator
**As a** developer, **I want** to see which files break for a specific kind of change **so that** I can plan a safe edit.
- Change kinds: remove/rename, change signature, change behavior, delete file. Targets: a symbol, an HTTP route, or the whole file.
- Verdicts: BREAKS (references the symbol directly), RE-TEST (transitive), WATCH (behavior change).
- Importers with no matched reference say "No matched reference … dynamic or namespace access cannot be ruled out". The simulator never says "safe".

## GI-4: Cycle Breaker
**As a** developer, **I want** a concrete plan to break a circular dependency **so that** I can untangle it without trial and error.
- Shows the shortest loop path (A → B → … → A) and the imports whose removal alone breaks the loop, each verified by re-running cycle detection. If no single import works, it shows a greedy cut set labeled "Partial plan" unless verification passes.
- "Focus cycle on graph" dims every file outside the cycle.
- "Ask AI how to break cycle" submits a fixed question that names the loop and the verified cuts.

## GI-5: Generate Refactor Diff
**As a** developer, **I want** a ready-to-review patch that breaks a cycle **so that** I can go from diagnosis to a pull request quickly.
- "Generate Refactor Diff" (Cycle Breaker) requests a unified diff from `/api/ask`. The diff moves the names used across one cut import into a new `*_contracts` (Python) or `*.contracts` (JS/TS) module.
- An AI diff is shown, labeled "AI draft", only if every file it touches is in the parsed graph or is the proposed contracts file.
- Otherwise (no key, rate limit, fallback, or invalid diff) a deterministic template is shown, labeled "Template from parsed source". It:
  - copies the definitions verbatim from the source preview;
  - re-exports them from the original file;
  - repoints the importing file.
- If the definitions extend past the analyzed preview, the panel explains why there is no template instead of guessing.
- "Copy Patch" copies the shown diff.
- Acceptance: on Python and TypeScript cycles, `git apply --check` accepts the template, the re-parsed result has no cycle, and the Python result still imports and runs.

## GI-6: GitHub-native Mermaid export
**As a** developer writing a PR, **I want** to paste the dependency map into GitHub **so that** reviewers see the impact without leaving the PR.
- "Copy Mermaid" (inspector export bar and Export menu) copies a fenced block in this form: ```` ```mermaid ```` then `flowchart LR`.
- Nodes are grouped in one subgraph per top-level folder.
- The active blast radius is styled (seed, direct, transitive). Edges inside a cycle are drawn as `-.->|cycle|` and HTTP calls as `-->|HTTP|`.
- At most 500 edges (GitHub's limit), cycle edges first, with a `%%` note when capped.

## GI-7: Cross-language bridges and refactoring waves
- "Cross-language bridges" highlights TS/JS → Python HTTP `calls` edges and dims other files.
- "Refactoring Waves (dependency-first)" groups files into dependency-first waves of parallel PRs, with each cycle as one step.
