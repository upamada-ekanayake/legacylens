import os

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware

from .agent_engine import get_provider, run_codebase_agent
from .github_fetcher import FetchError, fetch_github_graph
from .graph_engine import compute_blast_radius
from .models import (
    AnalyzeRequest,
    AskRequest,
    AskResponse,
    GraphPayload,
    ImpactReport,
    ImpactRequest,
)
from .sample_data import get_sample_graph

app = FastAPI(title="LegacyLens API", version="0.2.0")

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
        "endpoints": ["/api/status", "/api/analyze", "/api/sample", "/api/impact", "/api/ask"],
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


@app.post("/api/analyze", response_model=GraphPayload)
async def analyze_codebase(payload: AnalyzeRequest) -> GraphPayload:
    if payload.use_sample or not payload.repo_url:
        return get_sample_graph()

    try:
        return await fetch_github_graph(payload.repo_url, max_files=50, max_depth=4)
    except FetchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    return await run_codebase_agent(
        question=payload.question,
        graph=payload.graph,
        selected_node_id=payload.selected_node_id,
        impact_report=payload.impact_report,
    )
