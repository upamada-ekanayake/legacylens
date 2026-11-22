/**
 * Fixed question wording for contextual "Ask AI" actions. Identical wording for the same file or
 * cycle hits the backend answer cache, and every name in a question comes from the parsed graph.
 */
import type { CodeEdge } from "./types";

const MAX_QUESTION = 1000;

export function whatBreaksQuestion(fileId: string): string {
  return `What breaks if I change ${fileId}? List the direct and transitive dependents and which of its symbols they use.`.slice(0, MAX_QUESTION);
}

export function breakCycleQuestion(path: string[], cuts: CodeEdge[]): string {
  const candidates = cuts
    .slice(0, 5)
    .map((e) => `${e.source} → ${e.target}${e.symbols?.length ? ` (uses ${e.symbols.slice(0, 4).join(", ")})` : ""}`)
    .join("; ");
  return (
    `How do I break the circular dependency ${path.join(" → ")}? ` +
    (candidates ? `Imports whose removal breaks it (checked by cycle detection): ${candidates}. ` : "") +
    "Which import should I cut or move first, and where should the shared code go?"
  ).slice(0, MAX_QUESTION);
}

/** Asks for a unified diff limited to the parsed files of one cut plus a single new contracts module. */
export function refactorDiffQuestion(path: string[], cut: CodeEdge, names: string[], newFile: string): string {
  return (
    `Write a concise unified git diff that breaks the circular dependency ${path.join(" → ")}. ` +
    `Move ${names.slice(0, 6).join(", ")} from ${cut.target} into a new file ${newFile}, make ${cut.target} re-export them, ` +
    `and change ${cut.source} to import them from ${newFile} instead of ${cut.target}. ` +
    `Only touch ${cut.source}, ${cut.target} and ${newFile}. Reply with one \`\`\`diff block, then at most two sentences.`
  ).slice(0, MAX_QUESTION);
}
