import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware

from . import db, job_runner
from .agent_engine import NO_KEY_MESSAGE, explain_pull_request, extract_references, get_provider, run_codebase_agent
from .compare import compare_snapshots
from .github_fetcher import FetchError, changed_files, fetch_github_graph, pull_request_shas, resolve_commit
from .graph_engine import compute_blast_radius, find_flow_path
from .models import (
    AnalyzeRequest,
    AskRequest,
    AskResponse,
    ChangedFile,
    CompareReport,
    ExplainPrRequest,
    ExplainPrResponse,
    GraphPayload,
    ImpactReport,
    ImpactRequest,
    JobStatus,
    PatchVerification,
    SaveReportRequest,
    SaveReportResponse,
    VerifyPatchRequest,
)
from .onboarding import get_onboarding_summary
from .patch_verify import verify_patch
from .sample_data import get_sample_graph

log = logging.getLogger("legacylens")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create the Postgres pool and schema when a database is configured, and close it on shutdown."""
    await db.init()
    try:
        yield
    finally:
        await db.close()


app = FastAPI(title="LegacyLens API", version="0.3.0", lifespan=lifespan)

# No credentials are used, so "*" is safe for a public demo API; set CORS_ORIGINS to restrict it.
_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", include_in_schema=False)
async def root() -> dict[str, object]:
    """Friendly landing for people who open the API URL in a browser. The UI is the Next.js app."""
    return {
        "service": "LegacyLens API",
        "version": app.version,
        "status": "ok",
        "ui": os.getenv("FRONTEND_URL", "http://localhost:3000"),
        "docs": "/docs",
        "health": "/health",
        "endpoints": ["/api/status", "/api/analyze", "/api/sample", "/api/impact", "/api/ask", "/api/jobs/{id}"],
    }


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/status")
async def api_status() -> dict[str, object]:
    """Lets the UI show the "no API key" banner on load. Never returns key material."""
    provider = get_provider()
    return {
        "ai_available": provider is not None,
        "provider": provider.name if provider else None,
        "model": provider.model if provider else None,
    }


@app.api_route("/api/sample", methods=["GET", "POST"], response_model=GraphPayload)
async def sample_graph() -> GraphPayload:
    """Shortcut for the "Load Sample" button: same as POST /api/analyze with {"use_sample": true}."""
    return get_sample_graph()


@app.post("/api/analyze", response_model=GraphPayload | JobStatus)
async def analyze_codebase(payload: AnalyzeRequest) -> GraphPayload | JobStatus:
    """Analyze a repo. With `async_job` and a database, a cache miss returns a job id to poll.

    Cache-first: a commit that already has a snapshot is served from Postgres without reading GitHub.
    """
    if payload.use_sample or not payload.repo_url:
        return get_sample_graph()

    if not payload.async_job or not db.available():
        try:
            return await fetch_github_graph(payload.repo_url, max_files=job_runner.MAX_FILES, max_depth=job_runner.MAX_DEPTH)
        except FetchError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        commit_sha = await resolve_commit(payload.repo_url)
    except FetchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        cached = await db.load_snapshot(commit_sha)
        if cached is not None:
            return JobStatus(status="done", commit_sha=commit_sha, graph=cached)
        job_id = await db.create_job(payload.repo_url, commit_sha)
    except Exception:
        log.exception("database read/write failed; falling back to a synchronous analysis")
        try:
            return await fetch_github_graph(payload.repo_url, max_files=job_runner.MAX_FILES, max_depth=job_runner.MAX_DEPTH)
        except FetchError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    job_runner.start(job_id, payload.repo_url, commit_sha)
    return JobStatus(status="pending", job_id=job_id, commit_sha=commit_sha)


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
async def job_status(job_id: str) -> JobStatus:
    """Poll a background analysis. `done` carries the graph, `failed` carries the message."""
    if not db.available():
        raise HTTPException(status_code=503, detail="Job storage is not configured on this server.")
    job = await db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Unknown job_id: {job_id}")
    status = str(job["status"])
    commit_sha = job["commit_sha"] if isinstance(job["commit_sha"], str) else None
    if status == "done" and commit_sha:
        graph = await db.load_snapshot(commit_sha)
        if graph is None:  # snapshot gone: say so instead of polling forever
            return JobStatus(status="failed", job_id=job_id, commit_sha=commit_sha, error="The saved graph is missing.")
        return JobStatus(status="done", job_id=job_id, commit_sha=commit_sha, graph=graph)
    if status == "failed":
        return JobStatus(status="failed", job_id=job_id, commit_sha=commit_sha, error=str(job["error_message"] or "Analysis failed."))
    return JobStatus(status=status, job_id=job_id, commit_sha=commit_sha)  # type: ignore[arg-type]


@app.get("/api/compare", response_model=CompareReport)
async def compare_commits(
    from_sha: str = Query(..., alias="from", min_length=1, max_length=64),
    to_sha: str = Query(..., alias="to", min_length=1, max_length=64),
) -> CompareReport:
    """Public-API breaking changes between two saved snapshots."""
    if not db.available():
        raise HTTPException(status_code=503, detail="Snapshot storage is not configured on this server.")
    before = await db.load_snapshot(from_sha)
    after = await db.load_snapshot(to_sha)
    missing = from_sha if before is None else to_sha if after is None else None
    if missing is not None or before is None or after is None:
        raise HTTPException(status_code=404, detail=f"No saved snapshot for commit {missing}.")
    return compare_snapshots(before, after, from_sha, to_sha)


@app.post("/api/impact", response_model=ImpactReport)
async def analyze_impact(payload: ImpactRequest) -> ImpactReport:
    nodes = payload.nodes
    edges = payload.edges
    if not nodes:
        sample = get_sample_graph()
        nodes = sample.nodes
        edges = sample.edges

    try:
        return compute_blast_radius(target_id=payload.target_id, nodes=nodes, edges=edges)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown target_id: {payload.target_id}") from exc


@app.post("/api/ask", response_model=AskResponse)
async def ask_codebase(payload: AskRequest) -> AskResponse:
    flow = None
    if payload.intent == "trace_flow":
        if not payload.selected_node_id or not payload.trace_target:
            raise HTTPException(status_code=422, detail="trace_flow needs selected_node_id and trace_target.")
        graph = payload.graph or get_sample_graph()
        flow = find_flow_path(graph.nodes, graph.edges, payload.selected_node_id, payload.trace_target)
        if flow is None:
            return AskResponse(
                answer=(
                    f"No path from `{payload.selected_node_id}` to `{payload.trace_target}` was found in the parsed "
                    "graph. This is a graph search only, so a connection through code outside the analyzed files is not seen."
                ),
                agent_trace=["flow: no path in the parsed graph"],
            )
    return await run_codebase_agent(
        question=payload.question,
        graph=payload.graph,
        selected_node_id=payload.selected_node_id,
        impact_report=payload.impact_report,
        flow=flow,
    )


@app.post("/api/onboarding")
async def onboarding_summary(payload: Optional[GraphPayload] = None) -> dict[str, object]:
    """Riskiest files, active cycles and likely entry points ("Start Here" data)."""
    return get_onboarding_summary(payload or get_sample_graph())


@app.post("/api/save-report", response_model=SaveReportResponse)
async def save_report(payload: SaveReportRequest) -> SaveReportResponse:
    """Name a saved snapshot so it can be shared by link. Link-based only, no accounts."""
    if not db.available():
        raise HTTPException(status_code=503, detail="Snapshot storage is not configured on this server.")
    try:
        saved = await db.save_report(payload.commit_sha, payload.report_name, payload.is_public)
    except Exception as exc:  # a duplicate report_name is a client error, not a server failure
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            raise HTTPException(status_code=409, detail="That report name is already used.") from exc
        raise
    if not saved:
        raise HTTPException(status_code=404, detail=f"No saved snapshot for commit {payload.commit_sha}.")
    return SaveReportResponse(report_name=payload.report_name, commit_sha=payload.commit_sha, is_public=payload.is_public)


@app.get("/api/reports/{report_name}", response_model=GraphPayload)
async def load_report(report_name: str) -> GraphPayload:
    """A public saved report, straight from Postgres: no GitHub call."""
    if not db.available():
        raise HTTPException(status_code=503, detail="Snapshot storage is not configured on this server.")
    graph = await db.load_report(report_name)
    if graph is None:
        raise HTTPException(status_code=404, detail=f"No public report named {report_name}.")
    return graph


@app.post("/api/verify-patch", response_model=PatchVerification)
async def verify_patch_endpoint(payload: VerifyPatchRequest) -> PatchVerification:
    """Apply a Cycle Breaker patch in a temp dir, re-parse, and report whether the cycle is gone."""
    return await asyncio.to_thread(verify_patch, payload.sources, payload.patch, payload.cycle_nodes)


@app.post("/api/ai/explain-pr", response_model=ExplainPrResponse)
async def explain_pr_endpoint(payload: ExplainPrRequest) -> ExplainPrResponse:
    """Explain a pull request from its changed files and their dependents in the parsed graph."""
    base, head = payload.from_sha, payload.to_sha
    title = f"{base}...{head}" if base and head else ""
    if payload.pr_number is not None:
        try:
            base, head, title = await pull_request_shas(payload.repo_url, payload.pr_number)
        except FetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not base or not head:
        raise HTTPException(status_code=422, detail="Provide pr_number, or both from_sha and to_sha.")

    diff = await changed_files(payload.repo_url, base, head)
    if diff is None:
        raise HTTPException(status_code=502, detail="GitHub did not return a diff for these commits.")
    changed_paths, removed_paths = diff

    graph = payload.graph
    if graph is None and db.available():
        graph = await db.load_snapshot(head)
    if graph is None:
        raise HTTPException(
            status_code=409, detail="No parsed graph for this commit. Analyze it first, or post the graph."
        )

    known = {n.id for n in graph.nodes if n.node_type == "file"}
    changed: list[ChangedFile] = []
    for path in sorted(changed_paths):
        if path not in known:
            continue
        impact = compute_blast_radius(path, graph.nodes, graph.edges)
        changed.append(
            ChangedFile(
                path=path,
                risk_score=impact.risk_score,
                direct_dependents=impact.direct_impacts,
                transitive_dependents=impact.transitive_impacts,
            )
        )

    provider = get_provider()
    if provider is None:
        return ExplainPrResponse(
            answer=NO_KEY_MESSAGE + " The changed files and their dependents are listed below.",
            changed_files=changed,
            removed_paths=sorted(removed_paths),
            available=False,
            agent_trace=["pr: no provider configured"],
        )

    answer, fallback_used, trace, error = await explain_pull_request(
        title or f"{base}...{head}", changed, sorted(removed_paths), provider
    )
    return ExplainPrResponse(
        answer=answer,
        changed_files=changed,
        removed_paths=sorted(removed_paths),
        referenced_nodes=extract_references(answer, graph),
        agent_trace=trace,
        fallback=fallback_used,
        error=error,
    )
