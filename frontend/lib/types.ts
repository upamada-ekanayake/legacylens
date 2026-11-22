// Mirrors backend/app/models.py. Keep in sync with the Pydantic schemas.

export type NodeKind = "file" | "module" | "symbol";
export type RiskLevel = "low" | "medium" | "high";
export type EdgeRelation = "imports" | "calls" | "extends";

export type SymbolKind = "function" | "class" | "constant" | "variable" | "interface" | "type" | "enum" | "route";
export type Language = "python" | "typescript" | "javascript";

/** Top-level definition read from the file's AST/source; `line` is the real source line. */
export interface SymbolInfo {
  name: string;
  kind: SymbolKind;
  line: number;
  exported: boolean;
}

export interface CodeNode {
  id: string;
  label: string;
  kind: NodeKind;
  path: string;
  summary: string;
  risk_level: RiskLevel;
  language?: Language | null;
  lines?: number | null;
  symbols?: SymbolInfo[];
  /** Imports that did not resolve to an analyzed file (packages, stdlib, files outside the analyzed set). */
  external_imports?: string[];
  /** Verbatim leading source lines (capped); preview line N is source line N. */
  source_preview?: string | null;
  source_preview_truncated?: boolean;
  /** Why the file yielded no symbols/imports (e.g. "SyntaxError at line 3: ..."); null when parsed. */
  parse_error?: string | null;
}

export interface CodeEdge {
  source: string; // source depends on target
  target: string;
  relation: EdgeRelation;
  /** Names defined in `target` that `source` references (imports, alias.attr uses, matched HTTP routes). */
  symbols?: string[];
}

export interface CycleInfo {
  nodes: string[];
  description: string;
}

export interface GraphPayload {
  source_type: "sample" | "github";
  repo_name: string;
  truncated: boolean;
  truncation_notice: string | null;
  nodes: CodeNode[];
  edges: CodeEdge[];
  cycles: CycleInfo[];
  ingestion?: "sample" | "git-trees" | "contents" | null;
  ref?: string | null;
  cached?: boolean;
  warnings?: string[];
}

export interface ImpactReport {
  target_id: string;
  direct_impacts: string[];
  transitive_impacts: string[];
  risk_score: number;
  notes: string;
  /** direct dependent -> symbols of the target it references */
  direct_symbol_usage?: Record<string, string[]>;
}

export interface AskResponse {
  answer: string;
  referenced_nodes: string[];
  agent_trace: string[] | null;
  available: boolean;
  /** Non-transient provider failure (bad key, unknown model); `answer` holds a readable message. */
  error: string | null;
  /** LLM was rate-limited / timed out: `answer` was computed deterministically from the parsed graph. */
  fallback?: boolean;
}

export interface ApiStatus {
  ai_available: boolean;
  provider: string | null;
  model: string | null;
}

/** Highlight class of a node relative to the current blast-radius selection. */
export type ImpactRole = "seed" | "direct" | "transitive" | "none";
