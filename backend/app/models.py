from typing import Literal, Optional

from pydantic import BaseModel, Field


SymbolKind = Literal["function", "class", "constant", "variable", "interface", "type", "enum", "route"]


class SymbolInfo(BaseModel):
    """A top-level definition read from the file's AST/source. `line` is the real 1-based source line."""

    name: str
    kind: SymbolKind
    line: int = Field(ge=1)
    exported: bool = True


class CodeNode(BaseModel):
    id: str
    label: str
    kind: Literal["file", "module", "symbol", "dependency"] = "file"
    # V2/V3 nodes next to the file nodes: functions, database tables and config keys. Every file-level
    # view (cycles, blast radius, health, exports, the canvas) must filter to node_type == "file".
    node_type: Literal["file", "function", "db_table", "config_key"] = "file"
    path: str
    summary: str = ""
    risk_level: Literal["low", "medium", "high"] = "low"
    # File-level facts (V2). `churn_count` = how many of the last N commits touched the file; 0 = not measured.
    is_test: bool = False
    churn_count: int = 0
    # Parsed facts (absent for hand-built graphs; never estimated).
    language: Optional[Literal["python", "typescript", "javascript", "go", "java", "csharp", "php"]] = None
    lines: Optional[int] = None
    symbols: list[SymbolInfo] = Field(default_factory=list)
    # Imports that did not resolve to an analyzed file: packages, stdlib, or files outside the analyzed set.
    external_imports: list[str] = Field(default_factory=list)
    # Verbatim leading source lines of the analyzed file (capped); line N of the preview is source line N.
    source_preview: Optional[str] = None
    source_preview_truncated: bool = False
    # Why this file yielded no symbols/imports (e.g. "SyntaxError at line 3: ..."); None when parsed.
    parse_error: Optional[str] = None
    # Function nodes only: the 1-based line where the function is declared, so the UI can jump there.
    start_line: Optional[int] = None


class CodeEdge(BaseModel):
    source: str
    target: str
    relation: Literal["imports", "calls", "extends", "contains", "uses"] = "imports"
    # Names defined in `target` that `source` references (imported names, alias.attr uses, matched HTTP routes).
    symbols: list[str] = Field(default_factory=list)


class CycleInfo(BaseModel):
    nodes: list[str]
    description: str


class GraphPayload(BaseModel):
    source_type: Literal["sample", "github"]
    repo_name: str
    truncated: bool = False
    truncation_notice: Optional[str] = None
    nodes: list[CodeNode]
    edges: list[CodeEdge]
    cycles: list[CycleInfo] = Field(default_factory=list)
    # Provenance of the analysis.
    ingestion: Optional[Literal["sample", "git-trees", "contents"]] = None
    ref: Optional[str] = None  # branch / tag analyzed
    cached: bool = False  # served from the in-memory analysis cache
    warnings: list[str] = Field(default_factory=list)


class AnalyzeRequest(BaseModel):
    repo_url: Optional[str] = None
    use_sample: bool = False
    # V2: run the analysis as a background job and answer with a job id to poll. Off by default so
    # existing clients and tests keep the synchronous GraphPayload contract.
    async_job: bool = False


class CompareChange(BaseModel):
    removed_symbol: str
    defined_in: str
    broken_importers: list[str] = Field(default_factory=list)


class CompareReport(BaseModel):
    """Public API diff between two saved snapshots."""

    from_sha: str
    to_sha: str
    changes: list[CompareChange] = Field(default_factory=list)
    note: str = ""


class FlowStep(BaseModel):
    """One node of a traced path. `via` is the relation used to reach it from the previous step."""

    id: str
    label: str
    node_type: Literal["file", "function", "db_table", "config_key"] = "file"
    path: str
    start_line: Optional[int] = None
    via: Optional[str] = None


class FlowPath(BaseModel):
    """Shortest graph path between two nodes. A heuristic: it does not follow runtime conditions."""

    start_id: str
    target_id: str
    steps: list[FlowStep] = Field(default_factory=list)
    note: str = ""


class ChangedFile(BaseModel):
    path: str
    risk_score: int = 0
    direct_dependents: list[str] = Field(default_factory=list)
    transitive_dependents: list[str] = Field(default_factory=list)


class ExplainPrResponse(BaseModel):
    answer: str
    changed_files: list[ChangedFile] = Field(default_factory=list)
    removed_paths: list[str] = Field(default_factory=list)
    referenced_nodes: list[str] = Field(default_factory=list)
    agent_trace: list[str] = Field(default_factory=list)
    fallback: bool = False
    available: bool = True
    error: Optional[str] = None


class JobStatus(BaseModel):
    """Answer of POST /api/analyze (async_job) and GET /api/jobs/{id}."""

    status: Literal["pending", "parsing", "done", "failed"]
    job_id: Optional[str] = None
    commit_sha: Optional[str] = None
    graph: Optional["GraphPayload"] = None
    error: Optional[str] = None


# Upper bounds for client-posted graphs (a 500-file analysis posts at most 500 files, plus a margin):
# rejects abuse with 422 instead of burning CPU or LLM tokens.
MAX_POSTED_NODES = 10_000
MAX_POSTED_EDGES = 50_000


class ImpactRequest(BaseModel):
    target_id: str = Field(min_length=1, max_length=1000)
    nodes: list[CodeNode] = Field(default_factory=list, max_length=MAX_POSTED_NODES)
    edges: list[CodeEdge] = Field(default_factory=list, max_length=MAX_POSTED_EDGES)


class ImpactReport(BaseModel):
    target_id: str
    direct_impacts: list[str] = Field(default_factory=list)
    transitive_impacts: list[str] = Field(default_factory=list)
    risk_score: int = 0
    notes: str = ""
    # direct dependent -> symbols of the target it references (from parsed edges)
    direct_symbol_usage: dict[str, list[str]] = Field(default_factory=dict)


class PostedGraph(GraphPayload):
    nodes: list[CodeNode] = Field(max_length=MAX_POSTED_NODES)
    edges: list[CodeEdge] = Field(max_length=MAX_POSTED_EDGES)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    graph: Optional[PostedGraph] = None
    selected_node_id: Optional[str] = None
    impact_report: Optional[ImpactReport] = None
    # V4: "trace_flow" asks for a graph path from `selected_node_id` to `trace_target`.
    intent: Literal["ask", "trace_flow"] = "ask"
    trace_target: Optional[str] = None  # node id, node_type (db_table/config_key) or "database"/"config"


class AskResponse(BaseModel):
    answer: str
    referenced_nodes: list[str] = Field(default_factory=list)
    agent_trace: Optional[list[str]] = None
    available: bool = True  # False only when no LLM API key is configured
    error: Optional[str] = None  # set when the LLM call failed for a non-transient reason (bad key, unknown model)
    # True when the LLM was rate-limited/timed out and `answer` was computed deterministically from the graph.
    fallback: bool = False


class SaveReportRequest(BaseModel):
    commit_sha: str = Field(min_length=1, max_length=64)
    report_name: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")
    is_public: bool = False


class SaveReportResponse(BaseModel):
    report_name: str
    commit_sha: str
    is_public: bool


class PatchVerification(BaseModel):
    """Result of applying a Cycle Breaker patch in a temp dir and re-parsing the files."""

    verified: bool
    message: str
    remaining_cycle: list[str] = Field(default_factory=list)
    applied_files: list[str] = Field(default_factory=list)
    new_files: list[str] = Field(default_factory=list)


class VerifyPatchRequest(BaseModel):
    sources: dict[str, str] = Field(default_factory=dict)  # path -> the source the patch applies to
    patch: str = Field(min_length=1, max_length=2_000_000)
    cycle_nodes: list[str] = Field(default_factory=list)


class ExplainPrRequest(BaseModel):
    repo_url: str
    pr_number: Optional[int] = None
    from_sha: Optional[str] = None
    to_sha: Optional[str] = None
    graph: Optional[PostedGraph] = None  # when omitted, the saved snapshot of `to_sha` is used


JobStatus.model_rebuild()
