"use client";

import { useCallback, useEffect, useEffectEvent, useRef, useState, type ReactNode } from "react";
import { API_URL, ApiError, analyzeRepo, askArchaeologist, fetchImpact, getStatus, loadSample } from "@/lib/api";
import type { LayoutMode } from "@/lib/graphLayout";
import type { ApiStatus, AskResponse, GraphPayload, ImpactReport } from "@/lib/types";
import ArchaeologistPanel, { type ChatMessage } from "./ArchaeologistPanel";
import Banner from "./Banner";
import BlastInspector from "./BlastInspector";
import CommandBar from "./CommandBar";
import ExportMenu from "./ExportMenu";
import GraphCanvas, { DEFAULT_FILTERS, type GraphFilters } from "./GraphCanvas";
import PresetChips, { type Preset } from "./PresetChips";
import QuickFinder from "./QuickFinder";
import Sidebar, { containment } from "./Sidebar";
import SimulateDiffModal from "./SimulateDiffModal";
import { IconBolt, IconDiff, IconLogo, IconRadar, IconSparkle, IconSpinner } from "./icons";

const errorText = (err: unknown) => (err instanceof Error ? err.message : "Unexpected error.");

/** Keep ?repo=<url> in the address bar so an analysis can be shared as a link. */
function syncRepoParam(repo: string | null) {
  const url = new URL(window.location.href);
  if (repo) url.searchParams.set("repo", repo);
  else url.searchParams.delete("repo");
  if (url.href !== window.location.href) window.history.replaceState(window.history.state, "", url);
}

const INGESTION_LABEL = { "git-trees": "Git Trees API", contents: "Contents API", sample: "bundled" } as const;

export default function Workbench() {
  // backend / AI status
  const [status, setStatus] = useState<ApiStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [checkingStatus, setCheckingStatus] = useState(true);
  const [askUnavailable, setAskUnavailable] = useState(false);

  // codebase
  const [repoUrl, setRepoUrl] = useState("");
  const [graph, setGraph] = useState<GraphPayload | null>(null);
  const [busy, setBusy] = useState<"repo" | "sample" | null>(null);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);
  const [truncationDismissed, setTruncationDismissed] = useState(false);
  const [loadedIn, setLoadedIn] = useState<number | null>(null);
  const [booting, setBooting] = useState(true); // until the first analysis (auto-load) settles

  // blast radius
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [impact, setImpact] = useState<ImpactReport | null>(null);
  const [impactLoadingId, setImpactLoadingId] = useState<string | null>(null);
  const [impactError, setImpactError] = useState<string | null>(null);
  const impactSeq = useRef(0);

  // view
  const [mode, setMode] = useState<LayoutMode>("dag");
  const [filters, setFilters] = useState<GraphFilters>(DEFAULT_FILTERS);
  const [rightTab, setRightTab] = useState<"blast" | "ai">("blast");
  const [diffOpen, setDiffOpen] = useState(false);
  // source preview: open state and the symbol line to highlight (seq re-triggers scroll on repeat clicks)
  const [previewOpen, setPreviewOpen] = useState(false);
  const [focus, setFocus] = useState<{ id: string; line: number; seq: number } | null>(null);
  const [finderOpen, setFinderOpen] = useState(false);

  // Quick-finder shortcuts: "/" or Ctrl/Cmd+K, ignored while typing in a field.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      const el = e.target as HTMLElement | null;
      if (el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName))) return;
      const slash = e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey;
      const ctrlK = (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k";
      if (slash || ctrlK) {
        e.preventDefault();
        setFinderOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // chat
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [asking, setAsking] = useState(false);
  const [askStartedAt, setAskStartedAt] = useState(0);
  const messageSeq = useRef(0);

  const fetchStatus = useCallback(() => {
    getStatus()
      .then((s) => {
        setStatus(s);
        setStatusError(null);
        if (s.ai_available) setAskUnavailable(false);
      })
      .catch((err: unknown) => {
        // An HTTP status means the backend is reachable (e.g. an older build without /api/status):
        // treat AI as "unknown but try"; /api/ask still reports available=false if there is no key.
        if (err instanceof ApiError && err.status !== null) {
          setStatus(null);
          setStatusError(null);
        } else {
          setStatusError(errorText(err));
        }
      })
      .finally(() => setCheckingStatus(false));
  }, []);

  useEffect(() => {
    fetchStatus();
  }, [fetchStatus]);

  const recheckStatus = () => {
    setCheckingStatus(true);
    fetchStatus();
  };

  const aiState: "checking" | "available" | "unavailable" | "offline" = checkingStatus
    ? "checking"
    : statusError
      ? "offline"
      : status?.ai_available === false || askUnavailable
        ? "unavailable"
        : "available";
  const aiLabel = status?.ai_available ? `${status.provider} · ${status.model}` : null;

  const activeImpact = impact && impact.target_id === selectedId ? impact : null;

  const runAnalysis = async (kind: "repo" | "sample", urlOverride?: string) => {
    const url = (urlOverride ?? repoUrl).trim();
    setBusy(kind);
    setAnalyzeError(null);
    const started = performance.now();
    try {
      const payload = kind === "sample" ? await loadSample() : await analyzeRepo(url);
      syncRepoParam(kind === "repo" ? url : null);
      impactSeq.current++; // drop any in-flight impact request for the old graph
      setGraph(payload);
      setSelectedId(null);
      setImpact(null);
      setImpactError(null);
      setImpactLoadingId(null);
      setFocus(null);
      setTruncationDismissed(false);
      setFilters((f) => ({ ...f, query: "" }));
      setLoadedIn((performance.now() - started) / 1000);
      if (statusError) fetchStatus(); // backend evidently reachable again
    } catch (err) {
      setAnalyzeError(errorText(err));
    } finally {
      setBusy(null);
      setBooting(false);
    }
  };

  // First impression: open straight into a live graph. A shareable ?repo=<url> analyzes that repo
  // instead; otherwise the bundled sample loads (no network, < 2s). Deferred so StrictMode's
  // double-mount in dev cancels the first timer and only one request is sent.
  const initialLoad = useEffectEvent(() => {
    const shared = new URLSearchParams(window.location.search).get("repo");
    if (shared) {
      setRepoUrl(shared);
      void runAnalysis("repo", shared);
    } else {
      void runAnalysis("sample");
    }
  });
  useEffect(() => {
    const timer = setTimeout(initialLoad, 0);
    return () => clearTimeout(timer);
  }, []);

  const selectNode = (id: string) => {
    if (!graph || !graph.nodes.some((n) => n.id === id)) return;
    const seq = ++impactSeq.current;
    setSelectedId(id);
    setImpactError(null);
    setImpactLoadingId(id);
    fetchImpact(id, graph.nodes, graph.edges)
      .then((report) => {
        if (seq === impactSeq.current) setImpact(report);
      })
      .catch((err: unknown) => {
        if (seq === impactSeq.current) setImpactError(`Blast radius failed: ${errorText(err)}`);
      })
      .finally(() => {
        if (seq === impactSeq.current) setImpactLoadingId(null);
      });
  };

  const ask = async (question: string): Promise<{ response: AskResponse; messageId: number } | null> => {
    setMessages((m) => [...m, { id: ++messageSeq.current, role: "user", text: question }]);
    setAsking(true);
    const started = Date.now();
    setAskStartedAt(started);
    try {
      const response = await askArchaeologist({
        question,
        graph,
        selected_node_id: selectedId,
        impact_report: activeImpact,
      });
      if (!response.available) setAskUnavailable(true);
      const messageId = ++messageSeq.current;
      setMessages((m) => [...m, { id: messageId, role: "assistant", response, elapsedMs: Date.now() - started }]);
      return { response, messageId };
    } catch (err) {
      const text = err instanceof ApiError ? err.message : `AI request failed: ${errorText(err)}`;
      setMessages((m) => [...m, { id: ++messageSeq.current, role: "error", text }]);
      return null;
    } finally {
      setAsking(false);
    }
  };

  /** Select `fileId` (running impact if it changed), open its source preview at `name`'s parsed line. */
  const focusSymbol = (fileId: string, name: string) => {
    const node = graph?.nodes.find((n) => n.id === fileId);
    const symbol = node?.symbols?.find((s) => s.name === name);
    if (!node || !symbol) return;
    if (fileId !== selectedId) selectNode(fileId);
    setFocus((f) => ({ id: fileId, line: symbol.line, seq: (f?.seq ?? 0) + 1 }));
    setPreviewOpen(true);
    setRightTab("blast");
  };

  /** AI citation of a file: select it on the graph, run impact, show its inspector. */
  const citeFile = (id: string) => {
    if (id !== selectedId) selectNode(id);
    setRightTab("blast");
  };

  const pickPreset = (preset: Preset) => {
    if (preset.url) {
      setRepoUrl(preset.url);
      void runAnalysis("repo", preset.url);
    } else {
      void runAnalysis("sample");
    }
  };

  const askAbout = (id: string) => {
    if (id !== selectedId) selectNode(id);
    setDraft(`What breaks if ${id} changes, and how risky is it?`);
    setRightTab("ai");
  };

  const selectedNode = graph?.nodes.find((n) => n.id === selectedId) ?? null;

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-slate-100 text-slate-900">
      <CommandBar
        repoUrl={repoUrl}
        onRepoUrlChange={setRepoUrl}
        onAnalyze={() => void runAnalysis("repo")}
        onLoadSample={() => void runAnalysis("sample")}
        busy={busy}
        graph={graph}
        aiState={aiState}
        aiLabel={aiLabel}
        onOpenAi={() => setRightTab("ai")}
      />

      {/* context row */}
      <div className="flex h-10 shrink-0 items-center gap-2 border-b border-slate-200 bg-white px-3 text-xs whitespace-nowrap md:px-4">
        <nav aria-label="Breadcrumb" className="flex min-w-0 flex-1 items-center gap-1.5 text-slate-500">
          {graph ? (
            <>
              <span className="shrink-0 font-semibold text-slate-800">{graph.repo_name}</span>
              <span
                className={`shrink-0 rounded px-1.5 py-px text-[10px] font-semibold uppercase ${
                  graph.source_type === "sample" ? "bg-amber-50 text-amber-700" : "bg-slate-100 text-slate-600"
                }`}
              >
                {graph.source_type}
              </span>
              {graph.ref && (
                <span className="hidden shrink-0 items-center rounded bg-slate-100 px-1.5 py-px font-mono text-[10px] text-slate-600 lg:inline-flex" title="Branch or tag analyzed">
                  {graph.ref}
                </span>
              )}
              {graph.ingestion && graph.ingestion !== "sample" && (
                <span className="hidden shrink-0 rounded bg-slate-100 px-1.5 py-px text-[10px] text-slate-600 2xl:inline" title="How files were listed">
                  {INGESTION_LABEL[graph.ingestion]}
                </span>
              )}
              {graph.cached && (
                <span className="shrink-0 rounded bg-emerald-50 px-1.5 py-px text-[10px] font-semibold text-emerald-700" title="Served from the 5-minute analysis cache">
                  cached
                </span>
              )}
              {selectedNode && (
                <>
                  <span className="shrink-0 text-slate-300">/</span>
                  <code className="min-w-0 truncate rounded bg-sky-50 px-1.5 py-0.5 font-mono text-sky-700" title={selectedNode.path}>
                    {selectedNode.path}
                  </code>
                  {activeImpact && (
                    <span
                      className="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold"
                      style={{
                        color: containment(activeImpact.risk_score).color,
                        background: `${containment(activeImpact.risk_score).color}14`,
                      }}
                    >
                      {activeImpact.risk_score}/100 blast radius
                    </span>
                  )}
                </>
              )}
              {!selectedNode && loadedIn !== null && (
                <span className="truncate text-slate-400">
                  · {graph.nodes.length} files analyzed in {loadedIn.toFixed(2)}s
                </span>
              )}
            </>
          ) : (
            <span className="truncate">No codebase loaded</span>
          )}
        </nav>
        <PresetChips
          activeRepo={graph?.source_type === "github" ? graph.repo_name : null}
          isSample={graph?.source_type === "sample"}
          busy={busy}
          pendingUrl={repoUrl}
          onPick={pickPreset}
        />
        <button
          type="button"
          onClick={() => setDiffOpen(true)}
          disabled={!activeImpact}
          title={activeImpact ? "Simulate a breaking change to the selected file" : "Select a file first"}
          className="flex h-7 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-rose-200 bg-rose-50 px-2.5 font-medium text-rose-700 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <IconDiff size={13} />
          <span className="hidden sm:inline">Simulate Diff</span>
        </button>
        <ExportMenu graph={graph} impact={activeImpact} />
      </div>

      {/* banners */}
      {statusError && (
        <Banner
          tone="error"
          className="border-x-0 border-t-0"
          action={
            <button type="button" onClick={recheckStatus} className="font-semibold underline">
              Retry
            </button>
          }
        >
          {statusError} Start it with <code className="font-mono">uvicorn app.main:app --port 8000</code> in <code className="font-mono">backend/</code>{" "}
          (API: <code className="font-mono">{API_URL}</code>).
        </Banner>
      )}
      {analyzeError && (
        <Banner
          tone="error"
          className="border-x-0 border-t-0"
          onDismiss={() => setAnalyzeError(null)}
          action={
            <button type="button" onClick={() => void runAnalysis("sample")} className="font-semibold underline">
              Load sample instead
            </button>
          }
        >
          {analyzeError}
        </Banner>
      )}
      {graph && (graph.truncated || (graph.warnings?.length ?? 0) > 0) && !truncationDismissed && (
        <Banner
          tone="warning"
          title={graph.truncated ? "Large repository:" : "Partial analysis:"}
          className="border-x-0 border-t-0"
          onDismiss={() => setTruncationDismissed(true)}
        >
          {[graph.truncated ? (graph.truncation_notice ?? "Only part of the repository was analyzed.") : null, ...(graph.warnings ?? [])]
            .filter(Boolean)
            .join(" ")}
        </Banner>
      )}

      <main className="flex min-h-0 flex-1 flex-col overflow-y-auto md:flex-row md:overflow-hidden">
        {graph && (
          <Sidebar graph={graph} impact={impact} selectedId={selectedId} filters={filters} onFiltersChange={setFilters} onSelect={selectNode} />
        )}

        <section className="flex min-h-[460px] min-w-0 flex-1 flex-col md:min-h-0" aria-label="Dependency graph">
          {graph ? (
            graph.nodes.length > 0 ? (
              <GraphCanvas
                graph={graph}
                impact={impact}
                selectedId={selectedId}
                loadingId={impactLoadingId}
                mode={mode}
                filters={filters}
                onModeChange={setMode}
                onFiltersChange={setFilters}
                onSelect={selectNode}
                onOpenFinder={() => setFinderOpen(true)}
              />
            ) : (
              <EmptyState onLoadSample={() => void runAnalysis("sample")} busy={busy} message="This analysis returned no files." />
            )
          ) : booting ? (
            <BootState label={busy === "repo" ? `Analyzing ${repoUrl}…` : "Excavating the bundled sample codebase…"} />
          ) : (
            <EmptyState onLoadSample={() => void runAnalysis("sample")} busy={busy} />
          )}
        </section>

        <section
          className="flex min-h-[560px] w-full shrink-0 flex-col border-t border-slate-200 bg-white md:min-h-0 md:w-[380px] md:border-t-0 md:border-l xl:w-[420px]"
          aria-label="Inspector"
        >
          <div role="tablist" className="flex h-11 shrink-0 items-center gap-1 border-b border-slate-200 px-2 whitespace-nowrap">
            <TabButton active={rightTab === "blast"} onClick={() => setRightTab("blast")}>
              <IconRadar size={14} /> Blast Telemetry
            </TabButton>
            <TabButton active={rightTab === "ai"} onClick={() => setRightTab("ai")}>
              <IconSparkle size={14} /> Archaeologist AI
              {aiState === "unavailable" && <span className="h-1.5 w-1.5 rounded-full bg-amber-500" title="AI unavailable" />}
              {asking && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-violet-500" title="Answer in progress" />}
            </TabButton>
          </div>
          <div className="min-h-0 flex-1">
            {rightTab === "blast" ? (
              graph ? (
                <BlastInspector
                  graph={graph}
                  selectedId={selectedId}
                  impact={impact}
                  loading={impactLoadingId !== null}
                  error={impactError}
                  onRetry={() => selectedId && selectNode(selectedId)}
                  onSelect={selectNode}
                  onSimulate={() => setDiffOpen(true)}
                  onAskAbout={askAbout}
                  onFocusSymbol={focusSymbol}
                  focus={focus}
                  previewOpen={previewOpen}
                  onTogglePreview={() => setPreviewOpen((o) => !o)}
                />
              ) : (
                <div className="p-4 text-xs text-slate-500">Load a codebase to inspect blast radius.</div>
              )
            ) : (
              <ArchaeologistPanel
                graph={graph}
                selectedId={selectedId}
                aiState={aiState}
                onRecheck={recheckStatus}
                draft={draft}
                onDraftChange={setDraft}
                messages={messages}
                asking={asking}
                askStartedAt={askStartedAt}
                onAsk={ask}
                onClear={() => setMessages([])}
                onCiteFile={citeFile}
                onCiteSymbol={focusSymbol}
              />
            )}
          </div>
        </section>
      </main>

      {finderOpen && graph && (
        <QuickFinder
          graph={graph}
          onClose={() => setFinderOpen(false)}
          onPick={(pick) => (pick.type === "file" ? citeFile(pick.id) : focusSymbol(pick.id, pick.name))}
        />
      )}
      {graph && activeImpact && <SimulateDiffModal open={diffOpen} onClose={() => setDiffOpen(false)} graph={graph} impact={activeImpact} />}
    </div>
  );
}

function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={`flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium ${
        active ? "bg-sky-50 text-sky-700 ring-1 ring-sky-200" : "text-slate-500 hover:bg-slate-50 hover:text-slate-800"
      }`}
    >
      {children}
    </button>
  );
}

function BootState({ label }: { label: string }) {
  return (
    <div
      className="flex h-full items-center justify-center p-6"
      style={{ backgroundImage: "radial-gradient(circle, #cbd5e1 1px, transparent 1px)", backgroundSize: "20px 20px" }}
      aria-live="polite"
    >
      <p className="flex max-w-md items-center gap-2 truncate rounded-full border border-slate-200 bg-white px-4 py-2 text-xs text-slate-600 shadow-sm">
        <IconSpinner size={14} className="shrink-0 text-sky-500" />
        <span className="truncate">{label}</span>
      </p>
    </div>
  );
}

function EmptyState({ onLoadSample, busy, message }: { onLoadSample: () => void; busy: "repo" | "sample" | null; message?: string }) {
  return (
    <div
      className="flex h-full items-center justify-center p-6"
      style={{ backgroundImage: "radial-gradient(circle, #cbd5e1 1px, transparent 1px)", backgroundSize: "20px 20px" }}
    >
      <div className="max-w-md rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
        <span className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-sky-600 text-white">
          <IconLogo size={22} />
        </span>
        <h1 className="text-base font-semibold text-slate-900">{message ?? "Excavate a codebase"}</h1>
        <p className="mt-1 text-xs leading-relaxed text-slate-500">
          Paste a public GitHub URL above (up to 50 <code className="font-mono">.py</code>/<code className="font-mono">.ts</code>/
          <code className="font-mono">.js</code> files), or load the bundled sample. Then click any file to see what breaks if it changes.
        </p>
        <button
          type="button"
          onClick={onLoadSample}
          disabled={busy !== null}
          className="mt-4 inline-flex h-9 items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-4 text-xs font-semibold text-amber-800 hover:bg-amber-100 disabled:opacity-50"
        >
          <IconBolt size={14} /> Load Sample (Py + TS)
        </button>
      </div>
    </div>
  );
}
