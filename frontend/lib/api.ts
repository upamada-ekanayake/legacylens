import type { ApiStatus, AskResponse, CodeEdge, CodeNode, GraphPayload, ImpactReport, JobStatus, PatchVerification } from "./types";

// Literal reference so Next.js inlines it at build time.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function detailToMessage(detail: unknown, status: number): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  // FastAPI 422 validation errors: [{ loc, msg, type }]
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === "string") return `Invalid request: ${first.msg}`;
  }
  return `Request failed (HTTP ${status}).`;
}

async function request<T>(path: string, init: RequestInit & { timeoutMs: number }): Promise<T> {
  const { timeoutMs, ...rest } = init;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...rest,
      headers: { "Content-Type": "application/json", ...(rest.headers ?? {}) },
      signal: controller.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError(`The backend did not respond within ${Math.round(timeoutMs / 1000)}s.`, null);
    }
    throw new ApiError(`Cannot reach the LegacyLens backend at ${API_URL}. Is it running?`, null);
  } finally {
    clearTimeout(timer);
  }

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // non-JSON body; handled below
  }
  if (!response.ok) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    throw new ApiError(detailToMessage(detail, response.status), response.status);
  }
  return body as T;
}

/** Errors that mean "the engine is waking up / briefly unreachable" (Render cold start, proxy 502/503/504). */
export function isWakingError(err: unknown): boolean {
  return err instanceof ApiError && (err.status === null || err.status === 502 || err.status === 503 || err.status === 504);
}

/** Back-off covering a ~45 s free-tier cold start. */
export const WAKE_RETRY_DELAYS_MS = [1_500, 3_000, 5_000, 8_000, 12_000, 15_000];

/**
 * Retry `fn` while the backend is waking. Non-waking errors (4xx, validation) are thrown at once.
 * `isCancelled` stops retrying when the result is no longer wanted (e.g. another node was clicked).
 */
export async function withWakeRetry<T>(
  fn: () => Promise<T>,
  opts: { onRetry?: (attempt: number) => void; isCancelled?: () => boolean; delaysMs?: number[] } = {},
): Promise<T> {
  const delays = opts.delaysMs ?? WAKE_RETRY_DELAYS_MS;
  for (let attempt = 0; ; attempt++) {
    try {
      return await fn();
    } catch (err) {
      if (!isWakingError(err) || attempt >= delays.length || opts.isCancelled?.()) throw err;
      opts.onRetry?.(attempt + 1);
      await new Promise((resolve) => setTimeout(resolve, delays[attempt]));
      if (opts.isCancelled?.()) throw err;
    }
  }
}

export function getStatus(): Promise<ApiStatus> {
  return request<ApiStatus>("/api/status", { method: "GET", timeoutMs: 5_000 });
}

/** V2 job polling: how often and how long the UI waits for a background analysis. */
export const JOB_POLL_MS = 2_000;
export const JOB_MAX_WAIT_MS = 180_000;

function isJobStatus(body: GraphPayload | JobStatus): body is JobStatus {
  return "status" in body && !("nodes" in body);
}

export function getJob(jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "GET", timeoutMs: 10_000 });
}

/** Poll a pending job every 2 s until it finishes, then return the graph. */
async function waitForJob(job: JobStatus): Promise<GraphPayload> {
  if (!job.job_id) throw new ApiError("The server did not return a job id.", null);
  const started = Date.now();
  let current: JobStatus = job;
  while (current.status === "pending" || current.status === "parsing") {
    if (Date.now() - started > JOB_MAX_WAIT_MS) {
      throw new ApiError("The analysis is taking longer than 3 minutes. Try a smaller repository.", null);
    }
    await new Promise((resolve) => setTimeout(resolve, JOB_POLL_MS));
    current = await getJob(job.job_id);
  }
  if (current.status === "failed") throw new ApiError(current.error || "Analysis failed.", 400);
  if (!current.graph) throw new ApiError("Analysis finished but returned no graph.", null);
  return current.graph;
}

/**
 * Analyze a repo. The backend answers at once with a saved graph (cache hit) or with a job id; this
 * hides the difference from callers: a pending job is polled until the graph is ready.
 */
export async function analyzeRepo(repoUrl: string): Promise<GraphPayload> {
  const first = await request<GraphPayload | JobStatus>("/api/analyze", {
    method: "POST",
    body: JSON.stringify({ repo_url: repoUrl, use_sample: false, async_job: true }),
    timeoutMs: 30_000, // resolve-commit + cache lookup only; the parse happens in the background
  });
  return isJobStatus(first) ? waitForJob(first) : first;
}

export function loadSample(): Promise<GraphPayload> {
  return request<GraphPayload>("/api/analyze", {
    method: "POST",
    body: JSON.stringify({ use_sample: true }),
    timeoutMs: 5_000,
  });
}

/** Source previews are display-only; never post them back (keeps impact/ask payloads small). */
function withoutPreview(node: CodeNode): CodeNode {
  const lean = { ...node };
  delete lean.source_preview;
  delete lean.source_preview_truncated;
  return lean;
}

export function fetchImpact(targetId: string, nodes: CodeNode[], edges: CodeEdge[]): Promise<ImpactReport> {
  return request<ImpactReport>("/api/impact", {
    method: "POST",
    body: JSON.stringify({ target_id: targetId, nodes: nodes.map(withoutPreview), edges }),
    timeoutMs: 5_000,
  });
}

/** Backend applies the patch in a temp dir, re-parses, and re-checks the cycle (static check only). */
export function verifyPatch(payload: {
  sources: Record<string, string>;
  patch: string;
  cycle_nodes: string[];
}): Promise<PatchVerification> {
  return request<PatchVerification>("/api/verify-patch", {
    method: "POST",
    body: JSON.stringify(payload),
    timeoutMs: 45_000,
  });
}

export function askArchaeologist(payload: {
  question: string;
  graph: GraphPayload | null;
  selected_node_id: string | null;
  impact_report: ImpactReport | null;
  /** "trace_flow" asks the backend for the graph path to `trace_target` only. */
  intent?: "ask" | "trace_flow";
  trace_target?: string | null;
}): Promise<AskResponse> {
  const graph = payload.graph ? { ...payload.graph, nodes: payload.graph.nodes.map(withoutPreview) } : null;
  return request<AskResponse>("/api/ask", {
    method: "POST",
    body: JSON.stringify({ ...payload, graph }),
    timeoutMs: 60_000, // three LLM calls; usually 6-8s
  });
}

// ---------------------------------------------------------------- V5: onboarding and saved reports

export interface OnboardingRow {
  path: string;
  risk_score: number;
  direct: number;
  transitive: number;
  churn?: number;
  is_test?: boolean;
  language?: string;
}

export interface OnboardingSummary {
  files: number;
  riskiest: OnboardingRow[];
  cycles: { files: string[]; description: string }[];
  entry_points: { path: string; imported_by: number; symbols: number }[];
  note?: string;
}

/** Graph summaries come from the parsed graph server-side; no GitHub call. */
export function fetchOnboarding(graph?: GraphPayload | null): Promise<OnboardingSummary> {
  return request<OnboardingSummary>("/api/onboarding", {
    method: "POST",
    ...(graph ? { body: JSON.stringify(graph) } : {}),
    timeoutMs: 20_000,
  });
}

export function saveReport(payload: { commit_sha: string; report_name: string; is_public: boolean }) {
  return request<{ report_name: string; commit_sha: string; is_public: boolean }>("/api/save-report", {
    method: "POST",
    body: JSON.stringify(payload),
    timeoutMs: 15_000,
  });
}

/** A public saved report, read from Postgres. 404 means missing, private, or misnamed. */
export function loadReport(name: string): Promise<GraphPayload> {
  return request<GraphPayload>(`/api/reports/${encodeURIComponent(name)}`, { method: "GET", timeoutMs: 20_000 });
}
