"use client";

import { useSyncExternalStore, type FormEvent } from "react";
import { getTheme, setTheme, subscribeTheme, type Theme } from "@/lib/theme";
import type { GraphPayload } from "@/lib/types";
import { IconBolt, IconCycle, IconGit, IconLogo, IconMoon, IconRadar, IconSparkle, IconSpinner, IconSun } from "./icons";

interface Props {
  repoUrl: string;
  onRepoUrlChange: (value: string) => void;
  onAnalyze: () => void;
  onLoadSample: () => void;
  busy: "repo" | "sample" | null;
  graph: GraphPayload | null;
  aiState: "checking" | "available" | "unavailable" | "offline";
  aiLabel: string | null;
  onOpenAi: () => void;
}

function ThemeToggle() {
  const theme = useSyncExternalStore(subscribeTheme, getTheme, () => "daylight" as Theme);
  const next: Theme = theme === "midnight" ? "daylight" : "midnight";
  const label = theme === "midnight" ? "Midnight Lab" : "Daylight";
  return (
    <button
      type="button"
      onClick={() => setTheme(next)}
      aria-label={`Theme: ${label}. Switch to ${next === "midnight" ? "Midnight Lab" : "Daylight"}`}
      title={`Switch to ${next === "midnight" ? "Midnight Lab (dark)" : "Daylight (light)"}`}
      className="flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-200 px-2.5 text-xs font-medium leading-none text-slate-600 hover:bg-slate-50"
    >
      {theme === "midnight" ? <IconMoon size={14} /> : <IconSun size={14} />}
      <span className="hidden min-[1600px]:inline">{label}</span>
    </button>
  );
}

export default function CommandBar({
  repoUrl,
  onRepoUrlChange,
  onAnalyze,
  onLoadSample,
  busy,
  graph,
  aiState,
  aiLabel,
  onOpenAi,
}: Props) {
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (repoUrl.trim() && !busy) onAnalyze();
  };

  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-slate-200 bg-white px-3 whitespace-nowrap md:px-4">
      <div className="flex shrink-0 items-center gap-2">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-600 text-white">
          <IconLogo size={18} />
        </span>
        <div className="hidden leading-tight sm:block">
          <div className="flex items-center gap-1.5 whitespace-nowrap text-sm font-semibold leading-5 text-slate-900">
            LegacyLens
            <span className="inline-flex h-4 shrink-0 items-center rounded bg-sky-50 px-1.5 text-[10px] font-semibold leading-none text-sky-700 ring-1 ring-inset ring-sky-200">
              v0.2
            </span>
          </div>
          <div className="text-[11px] text-slate-500">Codebase archaeology &amp; blast radius</div>
        </div>
      </div>

      <form onSubmit={submit} className="flex min-w-0 flex-1 items-center gap-2">
        <label className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 focus-within:border-sky-400 focus-within:bg-white focus-within:ring-2 focus-within:ring-sky-100">
          <IconGit size={15} className="shrink-0 text-slate-400" />
          <span className="sr-only">Public GitHub repository URL</span>
          <input
            value={repoUrl}
            onChange={(e) => onRepoUrlChange(e.target.value)}
            placeholder="https://github.com/owner/repo"
            spellCheck={false}
            autoComplete="off"
            inputMode="url"
            className="h-full min-w-0 flex-1 bg-transparent font-mono text-xs text-slate-800 outline-none placeholder:text-slate-400"
          />
        </label>
        <button
          type="submit"
          disabled={!repoUrl.trim() || busy !== null}
          className="flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-sky-600 px-3 text-xs font-semibold text-white shadow-sm hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-50"
          title="Fetch up to 50 .py/.ts/.js files via the GitHub Git Trees API (Contents API fallback); no git clone"
        >
          {busy === "repo" ? <IconSpinner size={14} /> : <IconRadar size={14} />}
          <span className="hidden sm:inline">{busy === "repo" ? "Analyzing…" : "Analyze Repo"}</span>
        </button>
        <button
          type="button"
          onClick={onLoadSample}
          disabled={busy !== null}
          className="flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 text-xs font-semibold text-amber-800 hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-50"
          title="Load the bundled Python + TypeScript sample (no network)"
        >
          {busy === "sample" ? <IconSpinner size={14} /> : <IconBolt size={14} />}
          <span className="hidden sm:inline">Load Sample</span>
          <span className="hidden text-amber-700 lg:inline">(Py + TS)</span>
        </button>
      </form>

      {graph && (
        <div className="hidden h-9 shrink-0 items-center gap-2 whitespace-nowrap rounded-lg border border-slate-200 px-2.5 text-xs leading-none text-slate-600 min-[1360px]:flex">
          <span className="flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
            <b className="font-semibold text-slate-800">{graph.nodes.length}</b> files
          </span>
          <span className="text-slate-300" aria-hidden="true">•</span>
          <span>
            <b className="font-semibold text-slate-800">{graph.edges.length}</b> edges
          </span>
          <span className="text-slate-300" aria-hidden="true">•</span>
          <span className={`flex items-center gap-1 ${graph.cycles.length ? "text-rose-600" : ""}`}>
            <IconCycle size={12} />
            <b className="font-semibold">{graph.cycles.length}</b> {graph.cycles.length === 1 ? "cycle" : "cycles"}
          </span>
        </div>
      )}

      <button
        type="button"
        onClick={onOpenAi}
        className={`hidden h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 text-xs font-medium leading-none lg:flex ${
          aiState === "available"
            ? "border-violet-200 bg-violet-50 text-violet-700 hover:bg-violet-100"
            : aiState === "checking"
              ? "border-slate-200 text-slate-500"
              : "border-slate-200 bg-slate-50 text-slate-500 hover:bg-slate-100"
        }`}
        title={aiLabel ?? "Open the Archaeologist AI panel"}
      >
        <IconSparkle size={14} />
        {aiState === "available" ? "Ask AI" : aiState === "checking" ? "AI…" : aiState === "unavailable" ? "No AI key" : "AI offline"}
      </button>

      <ThemeToggle />
    </header>
  );
}
