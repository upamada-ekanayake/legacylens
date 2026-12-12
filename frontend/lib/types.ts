// Mirrors backend/app/models.py. Keep in sync with the Pydantic schemas.

export type NodeKind = "file" | "module" | "symbol" | "dependency";
export type RiskLevel = "low" | "medium" | "high";
export type EdgeRelation = "imports" | "calls" | "extends" | "contains" | "uses";

export type SymbolKind = "function" | "class" | "constant" | "variable" | "interface" | "type" | "enum" | "route";
export type Language = "python" | "typescript" | "javascript" | "go" | "java" | "csharp" | "php";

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
  /** V2/V3 nodes share the `nodes` array with file nodes. File-level views filter them out. */
  node_type?: "file" | "function" | "db_table" | "config_key";
  path: string;
  summary: string;
  risk_level: RiskLevel;
  /** Path-based fact: a test file's risk score is halved. */
  is_test?: boolean;
  /** How many of the last N commits touched this file (0 = not measured). */
  churn_count?: number;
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
  /** Function nodes only: the 1-based line where the function is declared. */
  start_line?: number | null;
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

/** Answer of POST /api/analyze with async_job, and of GET /api/jobs/{id}. */
export interface JobStatus {
  status: "pending" | "parsing" | "done" | "failed";
  job_id?: string | null;
  commit_sha?: string | null;
  graph?: GraphPayload | null;
  error?: string | null;
}

export interface PatchVerification {
  verified: boolean;
  message: string;
  remaining_cycle: string[];
  applied_files: string[];
  new_files: string[];
}

export interface CompareChange {
  removed_symbol: string;
  defined_in: string;
  broken_importers: string[];
}

export interface CompareReport {
  from_sha: string;
  to_sha: string;
  changes: CompareChange[];
  note: string;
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
