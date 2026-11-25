---
inclusion: auto
name: grounding-and-labels
description: Rules for anything that shows a score, metric, prediction, AI answer, citation or generated code/patch to the user. Use when adding or changing scores, exports, AI prompts, fallbacks or simulator wording.
---

# Grounding and Labeling Rules

Extends the product rule "never fabricate symbol names, file paths, or call relationships".

## Scores and metrics

- Every number shown must come from the parsed graph through a formula written in `design.md`.
- Heuristics are labeled `HEURISTIC` (or "heuristic" in prose) next to the number, with a hover/tooltip breakdown of every input (examples: the risk score, the architecture health badge).
- No line counts, blame data, call-site counts or coverage figures unless they were read from source.

## Predictions

- Say what the parser saw, not what will happen: "references it directly; likely to break", not "will break".
- When a file imports a module but no matched name was found, say "no matched reference" and that dynamic or namespace access cannot be ruled out. Never say "safe".
- A plan is "verified" only after re-running the check that proves it (for example, cycle detection with the cut applied). Otherwise label it partial.

## AI output

- AI answers cite only ids that exist in the graph (`extract_references` filters the rest).
- AI-written code or patches are shown only after validation against the graph (`validateAiPatch`), and are labeled "AI draft".
- Every AI feature has a deterministic fallback built from parsed facts, labeled as such ("graph-only fallback", "Template from parsed source"). Fallback answers are never cached.

## Generated code

- Generated code copies parsed source verbatim. It never invents identifiers. If the source needed is not in the analyzed preview, say so instead of guessing.
