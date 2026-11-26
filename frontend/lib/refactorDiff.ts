/**
 * "Generate Refactor Diff" for the Cycle Breaker.
 *
 * - `buildExtractionTemplate` is deterministic: it moves the names that one cycle import uses into a
 *   new contracts module, copying their definitions verbatim from the parsed source preview, and
 *   emits a unified diff with real line numbers and context. It never invents code.
 * - `validateAiPatch` accepts an AI-written ```diff only when every file it touches is in the parsed
 *   graph (or is the proposed new file), so a hallucinated path is never shown as a patch.
 */
import type { CodeEdge, CodeNode, GraphPayload, SymbolInfo } from "./types";

const CONTEXT = 3;
const TYPE_KINDS = new Set(["interface", "type"]);

export interface ExtractionCut {
  edge: CodeEdge;
  /** Names `edge.source` uses from `edge.target` that can be moved (non-route symbols defined there). */
  names: string[];
}

/** Cut imports (in plan order) that reference named, movable definitions. */
export function extractionCuts(graph: GraphPayload, cuts: CodeEdge[]): ExtractionCut[] {
  const nodes = new Map(graph.nodes.map((n) => [n.id, n]));
  const out: ExtractionCut[] = [];
  for (const edge of cuts) {
    if (edge.relation !== "imports" || !edge.symbols?.length) continue;
    const defined = new Map((nodes.get(edge.target)?.symbols ?? []).map((s) => [s.name, s]));
    const names = edge.symbols.filter((name) => defined.has(name) && defined.get(name)!.kind !== "route");
    if (names.length) out.push({ edge, names });
  }
  return out;
}

/**
 * The first cut whose definitions can be copied from the analyzed source, with its template.
 * If none can, the first cut and the reason (so the AI can still be asked about it).
 */
export function pickExtractionCut(graph: GraphPayload, cuts: CodeEdge[], cyclePath: string[] = []): ExtractionCut | null {
  return planExtraction(graph, cuts, cyclePath)?.cut ?? null;
}

export function planExtraction(
  graph: GraphPayload,
  cuts: CodeEdge[],
  cyclePath: string[],
): { cut: ExtractionCut; template: TemplateResult } | null {
  const candidates = extractionCuts(graph, cuts);
  let first: { cut: ExtractionCut; template: TemplateResult } | null = null;
  for (const cut of candidates) {
    const template = buildExtractionTemplate(graph, cut, cyclePath);
    if (template.ok) return { cut, template };
    first ??= { cut, template };
  }
  if (first && candidates.length > 1 && !first.template.ok) {
    first = { ...first, template: { ok: false, reason: `None of the ${candidates.length} cut imports has its definitions inside the analyzed source. ${first.template.reason}` } };
  }
  return first;
}

const dirname = (p: string) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "");
const basename = (p: string) => p.slice(p.lastIndexOf("/") + 1);
const splitExt = (name: string) => {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ""];
};
const join = (dir: string, name: string) => (dir ? `${dir}/${name}` : name);

/** Path of the new module for `targetId` (same folder): `x_contracts.py` or `x.contracts.ts`. */
export function contractsPath(target: CodeNode): string {
  const [stem, ext] = splitExt(basename(target.id));
  return join(dirname(target.id), target.language === "python" ? `${stem}_contracts${ext}` : `${stem}.contracts${ext}`);
}

function previewLines(node: CodeNode): string[] | null {
  if (!node.source_preview) return null;
  const lines = node.source_preview.replace(/\r\n?/g, "\n").split("\n");
  if (lines.length && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

const isTrailingNoise = (line: string, python: boolean) => {
  const t = line.trim();
  return t === "" || (python ? t.startsWith("@") || t.startsWith("#") : t.startsWith("//") || t.startsWith("/*") || t.startsWith("*"));
};

/**
 * 1-based inclusive line range of a top-level definition, bounded by the next parsed symbol.
 * Null when the definition is not fully inside the analyzed preview (previews stop at 400 lines),
 * so a template never copies a partial definition.
 */
function definitionRange(
  sym: SymbolInfo,
  symbols: SymbolInfo[],
  lines: string[],
  python: boolean,
  truncated: boolean,
): [number, number] | null {
  if (!Number.isInteger(sym.line) || sym.line < 1 || sym.line > lines.length) return null;
  let start = sym.line;
  if (python) while (start > 1 && (lines[start - 2] ?? "").trimStart().startsWith("@")) start--;
  const next = symbols.filter((s) => s.line > sym.line).reduce((m, s) => Math.min(m, s.line), Infinity);
  let end = Number.isFinite(next) ? next - 1 : lines.length;
  if (python) {
    // a top-level block ends at the next unindented statement
    for (let i = sym.line + 1; i <= end; i++) {
      const line = lines[i - 1];
      if (line && !/^[\s)\]}#]/.test(line)) {
        end = i - 1;
        break;
      }
    }
  } else {
    let depth = 0;
    let opened = false;
    for (let i = sym.line; i <= end; i++) {
      for (const ch of lines[i - 1] ?? "") {
        if ("{([".includes(ch)) {
          depth++;
          opened = true;
        } else if ("})]".includes(ch)) depth--;
      }
      if (depth <= 0 && (opened || (lines[i - 1] ?? "").trim().endsWith(";"))) {
        end = i;
        break;
      }
    }
  }
  while (end > sym.line && isTrailingNoise(lines[end - 1] ?? "", python)) end--;
  if (end > lines.length) return null; // definition runs past the analyzed preview
  if (truncated && end >= lines.length) return null; // it may continue beyond the preview
  return [start, end];
}

interface Replacement {
  start: number; // 1-based first replaced line (for insertions: the line it goes before)
  end: number; // inclusive; start - 1 for a pure insertion
  insert: string[];
}

/** Unified diff of one existing file with CONTEXT lines around each change. */
function fileDiff(path: string, lines: string[], replacements: Replacement[]): string[] {
  const reps = [...replacements].sort((a, b) => a.start - b.start);
  const hunks: Replacement[][] = [];
  for (const r of reps) {
    const last = hunks[hunks.length - 1];
    if (last && r.start - CONTEXT <= last[last.length - 1].end + CONTEXT + 1) last.push(r);
    else hunks.push([r]);
  }
  const out = [`diff --git a/${path} b/${path}`, `--- a/${path}`, `+++ b/${path}`];
  let delta = 0;
  for (const group of hunks) {
    const from = Math.max(1, group[0].start - CONTEXT);
    const to = Math.min(lines.length, group[group.length - 1].end + CONTEXT);
    const body: string[] = [];
    let removed = 0;
    let added = 0;
    let i = from;
    for (const r of group) {
      for (; i < r.start; i++) body.push(` ${lines[i - 1]}`);
      for (; i <= r.end; i++, removed++) body.push(`-${lines[i - 1]}`);
      for (const line of r.insert) {
        body.push(`+${line}`);
        added++;
      }
    }
    for (; i <= to; i++) body.push(` ${lines[i - 1]}`);
    const oldCount = to - from + 1;
    const newCount = oldCount - removed + added;
    out.push(`@@ -${from},${oldCount} +${from + delta},${newCount} @@`, ...body);
    delta += added - removed;
  }
  return out;
}

/** Import line in `source` that pulls from `target`, rewritten to point at the contracts module. */
function rewriteSourceImport(source: CodeNode, target: CodeNode, lines: string[]): Replacement | null {
  const [stem] = splitExt(basename(target.id));
  const esc = stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let next: string | null = null;
    if (source.language === "python") {
      const m = new RegExp(`^(\\s*(?:from|import)\\s+(?:[\\w.]*\\.)?)${esc}(\\b(?!\\.)[^\\n]*)$`).exec(line);
      if (m && /^\s*(from\s+\S+\s+import\b|import\s)/.test(line)) next = `${m[1]}${stem}_contracts${m[2]}`;
    } else {
      // only the module specifier: relative ("./", "../") or an @/ ~/ alias, ending in the target's stem
      const spec = new RegExp(`((?:from\\s*|require\\(\\s*)(["']))((?:\\.{1,2}|[@~])/(?:[^"']*/)?)${esc}((?:\\.[cm]?[jt]sx?)?)\\2`);
      if (spec.test(line)) next = line.replace(spec, (_all, lead: string, quote: string, dir: string, ext: string) => `${lead}${dir}${stem}.contracts${ext}${quote}`);
    }
    if (next !== null && next !== line) return { start: i + 1, end: i + 1, insert: [next] };
  }
  return null;
}

function contractsImport(graph: GraphPayload, target: CodeNode, names: string[], kinds: Map<string, string>): string[] {
  const [stem] = splitExt(basename(target.id));
  if (target.language === "python") {
    const dir = dirname(target.id);
    const isPackage = graph.nodes.some((n) => n.id === join(dir, "__init__.py"));
    const moduleName = isPackage ? `.${stem}_contracts` : `${target.id.replace(/\.py$/, "").replace(/\//g, ".")}_contracts`;
    return [`from ${moduleName} import ${names.join(", ")}  # noqa: F401 (re-exported for existing importers)`];
  }
  const spec = `./${stem}.contracts`;
  const types = names.filter((n) => TYPE_KINDS.has(kinds.get(n) ?? ""));
  const values = names.filter((n) => !TYPE_KINDS.has(kinds.get(n) ?? ""));
  const out: string[] = [];
  if (values.length) out.push(`import { ${values.join(", ")} } from "${spec}";`, `export { ${values.join(", ")} } from "${spec}";`);
  if (types.length) out.push(`import type { ${types.join(", ")} } from "${spec}";`, `export type { ${types.join(", ")} } from "${spec}";`);
  return out;
}

export type TemplateResult =
  | { ok: true; patch: string; newFile: string; moved: string[]; notes: string[] }
  | { ok: false; reason: string };

/** Never throws: an unexpected input shape becomes an explained "no template" result, not a crashed page. */
export function buildExtractionTemplate(graph: GraphPayload, cut: ExtractionCut, cyclePath: string[]): TemplateResult {
  try {
    return buildTemplate(graph, cut, cyclePath);
  } catch (err) {
    return { ok: false, reason: `Could not build a template from the parsed source (${err instanceof Error ? err.message : "unexpected input"}).` };
  }
}

function buildTemplate(graph: GraphPayload, cut: ExtractionCut, cyclePath: string[]): TemplateResult {
  const nodes = new Map(graph.nodes.map((n) => [n.id, n]));
  const source = nodes.get(cut.edge.source);
  const target = nodes.get(cut.edge.target);
  if (!source || !target) return { ok: false, reason: "The cut import refers to files outside the parsed graph." };
  const lines = previewLines(target);
  if (!lines) return { ok: false, reason: `No source preview is available for ${target.id}, so its definitions cannot be copied.` };
  const python = target.language === "python";
  const symbols = target.symbols ?? [];
  const kinds = new Map(symbols.map((s) => [s.name, s.kind]));

  const ranges: { name: string; range: [number, number] }[] = [];
  for (const name of cut.names) {
    const sym = symbols.find((s) => s.name === name);
    const range = sym && definitionRange(sym, symbols, lines, python, Boolean(target.source_preview_truncated));
    if (!range) return { ok: false, reason: `The definition of ${name} extends past the analyzed part of ${target.id}.` };
    ranges.push({ name, range });
  }
  ranges.sort((a, b) => a.range[0] - b.range[0]);
  for (let i = 1; i < ranges.length; i++) {
    if (ranges[i].range[0] <= ranges[i - 1].range[1]) return { ok: false, reason: "Moved definitions overlap in the parsed source." };
  }

  const newFile = contractsPath(target);
  if (nodes.has(newFile)) return { ok: false, reason: `${newFile} already exists in the analyzed repository.` };
  const header = python
    ? [`"""Definitions moved out of ${target.id} to break a circular import (LegacyLens template)."""`, ""]
    : [`// Definitions moved out of ${target.id} to break a circular import (LegacyLens template).`, ""];
  const body: string[] = [...header];
  ranges.forEach(({ range }, i) => {
    if (i > 0) body.push(...(python ? ["", ""] : [""]));
    body.push(...lines.slice(range[0] - 1, range[1]));
  });

  const targetReps: Replacement[] = ranges.map(({ range }, i) => ({
    start: range[0],
    end: range[1],
    insert: i === 0 ? contractsImport(graph, target, ranges.map((r) => r.name), kinds) : [],
  }));

  const notes = [
    `Moves ${ranges.map((r) => r.name).join(", ")} (used by ${source.id}) from ${target.id} into ${newFile}; ${target.id} re-exports them so other importers keep working.`,
    "Definitions are copied verbatim from the parsed source. Add any imports they need in the new file.",
  ];
  const out = [
    `# LegacyLens refactor template for the cycle ${cyclePath.join(" -> ")}.`,
    "# Deterministic, generated from parsed source; review before applying (git apply --check).",
    `diff --git a/${newFile} b/${newFile}`,
    "new file mode 100644",
    "--- /dev/null",
    `+++ b/${newFile}`,
    `@@ -0,0 +1,${body.length} @@`,
    ...body.map((l) => `+${l}`),
    ...fileDiff(target.id, lines, targetReps),
  ];

  const sourceLines = previewLines(source);
  const sourceRep = sourceLines && rewriteSourceImport(source, target, sourceLines);
  if (sourceLines && sourceRep) {
    out.push(...fileDiff(source.id, sourceLines, [sourceRep]));
    notes.push(`${source.id} now imports them from ${newFile}, which removes the ${source.id} → ${target.id} import. Re-run the analysis to confirm the loop is gone.`);
  } else {
    notes.push(`Could not find the import of ${target.id} in ${source.id}'s analyzed source: point it at ${newFile} by hand to break the loop.`);
  }
  return { ok: true, patch: out.join("\n") + "\n", newFile, moved: ranges.map((r) => r.name), notes };
}

export type AiPatchCheck = { ok: true; patch: string } | { ok: false; reason: string };

/** Accept the first ```diff block only if every touched file is parsed (or is `newFile`). */
export function validateAiPatch(answer: string, graph: GraphPayload, newFile: string): AiPatchCheck {
  const block = /```(?:diff|patch)[^\n]*\n([\s\S]*?)```/.exec(answer)?.[1];
  if (!block || !/^@@ /m.test(block)) return { ok: false, reason: "The AI reply did not contain a unified diff." };
  const known = new Set(graph.nodes.map((n) => n.id));
  const touched = new Set<string>();
  for (const m of block.matchAll(/^(?:---|\+\+\+) (?:[ab]\/)?(\S+)/gm)) if (m[1] !== "/dev/null") touched.add(m[1]);
  if (!touched.size) return { ok: false, reason: "The AI diff has no file headers." };
  const unknown = [...touched].filter((p) => !known.has(p) && p !== newFile);
  if (unknown.length) return { ok: false, reason: `The AI diff touched files that are not in the parsed graph (${unknown.slice(0, 3).join(", ")}).` };
  const mismatch = unverifiedLine(block, graph);
  if (mismatch) return { ok: false, reason: mismatch };
  return { ok: true, patch: block.endsWith("\n") ? block : `${block}\n` };
}

/**
 * Every removed ("-") and context (" ") line of an existing file must appear verbatim in that file's
 * parsed source preview, so an AI draft can never show code that is not in the repo.
 * Returns the reason for the first line that fails, or null when all lines check out.
 */
function unverifiedLine(block: string, graph: GraphPayload): string | null {
  const nodes = new Map(graph.nodes.map((n) => [n.id, n]));
  const sourceLines = new Map<string, Set<string>>();
  let current: string | null = null; // file id of the section being read, null for a new file
  let inHunk = false;
  for (const line of block.split("\n")) {
    const header = /^\+\+\+ (?:b\/)?(\S+)/.exec(line);
    if (header) {
      current = nodes.has(header[1]) ? header[1] : null;
      inHunk = false;
      continue;
    }
    if (line.startsWith("--- ") || line.startsWith("diff --git") || /^(new|deleted) file mode|^index /.test(line)) {
      inHunk = false;
      continue;
    }
    if (line.startsWith("@@")) {
      inHunk = true;
      continue;
    }
    if (!inHunk || !(line.startsWith("-") || line.startsWith(" "))) continue;
    const content = line.slice(1).replace(/\r$/, "");
    if (!content.trim()) continue; // blank lines carry no claim about the code
    if (current === null) return "The AI diff removes or keeps lines in a file that does not exist yet.";
    if (!sourceLines.has(current)) {
      const preview = nodes.get(current)?.source_preview;
      if (!preview) return `No source preview is available for ${current}, so the AI diff's lines cannot be checked.`;
      sourceLines.set(current, new Set(preview.replace(/\r\n?/g, "\n").split("\n")));
    }
    if (!sourceLines.get(current)!.has(content)) {
      const truncated = nodes.get(current)?.source_preview_truncated;
      return `The AI diff quotes a line that is not in the parsed source of ${current}${truncated ? " (or lies past the analyzed preview)" : ""}: "${content.trim().slice(0, 60)}".`;
    }
  }
  return null;
}
