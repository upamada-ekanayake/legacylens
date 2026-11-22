import type { ApiStatus, AskResponse, CodeEdge, CodeNode, GraphPayload, ImpactReport } from "./types";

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

export function analyzeRepo(repoUrl: string): Promise<GraphPayload> {
  return request<GraphPayload>("/api/analyze", {
    method: "POST",
    body: JSON.stringify({ repo_url: repoUrl, use_sample: false }),
    timeoutMs: 20_000, // backend caps GitHub ingestion at 10s
  });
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

export function askArchaeologist(payload: {
  question: string;
  graph: GraphPayload | null;
  selected_node_id: string | null;
  impact_report: ImpactReport | null;
}): Promise<AskResponse> {
  const graph = payload.graph ? { ...payload.graph, nodes: payload.graph.nodes.map(withoutPreview) } : null;
  return request<AskResponse>("/api/ask", {
    method: "POST",
    body: JSON.stringify({ ...payload, graph }),
    timeoutMs: 60_000, // three LLM calls; usually 6-8s
  });
}
