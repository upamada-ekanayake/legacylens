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
    kind: Literal["file", "module", "symbol"] = "file"
    path: str
    summary: str = ""
    risk_level: Literal["low", "medium", "high"] = "low"
    # Parsed facts (absent for hand-built graphs; never estimated).
    language: Optional[Literal["python", "typescript", "javascript"]] = None
    lines: Optional[int] = None
    symbols: list[SymbolInfo] = Field(default_factory=list)
    # Imports that did not resolve to an analyzed file: packages, stdlib, or files outside the analyzed set.
    external_imports: list[str] = Field(default_factory=list)
    # Verbatim leading source lines of the analyzed file (capped); line N of the preview is source line N.
    source_preview: Optional[str] = None
    source_preview_truncated: bool = False
    # Why this file yielded no symbols/imports (e.g. "SyntaxError at line 3: ..."); None when parsed.
    parse_error: Optional[str] = None


class CodeEdge(BaseModel):
    source: str
    target: str
    relation: Literal["imports", "calls", "extends"] = "imports"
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


# Upper bounds for client-posted graphs (analyses produce at most 50 files): rejects abuse with 422
# instead of burning CPU or LLM tokens.
MAX_POSTED_NODES = 500
MAX_POSTED_EDGES = 10_000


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


class AskResponse(BaseModel):
    answer: str
    referenced_nodes: list[str] = Field(default_factory=list)
    agent_trace: Optional[list[str]] = None
    available: bool = True  # False only when no LLM API key is configured
    error: Optional[str] = None  # set when the LLM call failed for a non-transient reason (bad key, unknown model)
    # True when the LLM was rate-limited/timed out and `answer` was computed deterministically from the graph.
    fallback: bool = False
