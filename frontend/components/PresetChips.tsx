"use client";

import { IconBolt, IconGit, IconSpinner } from "./icons";

export interface Preset {
  id: string;
  label: string;
  short: string;
  url: string | null; // null = bundled sample
  hint: string;
}

/** Small, public repos that analyze within the 50-file / 10 s budget (checked with the real fetcher). */
export const PRESETS: Preset[] = [
  { id: "sample", label: "Sample (Py + TS)", short: "Sample", url: null, hint: "Bundled Python + TypeScript project, no network" },
  {
    id: "requests",
    label: "psf/requests",
    short: "requests",
    url: "https://github.com/psf/requests",
    hint: "Python HTTP library: ~37 files, dense imports, a real circular dependency",
  },
  {
    id: "ky",
    label: "sindresorhus/ky",
    short: "ky",
    url: "https://github.com/sindresorhus/ky",
    hint: "TypeScript fetch client: shows the 50-file cap and truncation notice",
  },
];

interface Props {
  activeRepo: string | null; // graph.repo_name
  isSample: boolean;
  busy: "repo" | "sample" | null;
  pendingUrl: string;
  onPick: (preset: Preset) => void;
}

const repoOf = (url: string) => url.replace(/^https?:\/\/github\.com\//, "").toLowerCase();

export default function PresetChips({ activeRepo, isSample, busy, pendingUrl, onPick }: Props) {
  return (
    <div className="hidden shrink-0 items-center gap-1 whitespace-nowrap lg:flex" role="group" aria-label="Demo presets">
      <span className="mr-0.5 text-[11px] text-slate-400">Try</span>
      {PRESETS.map((p) => {
        const active = p.url ? activeRepo?.toLowerCase() === repoOf(p.url) : isSample;
        const loading = p.url ? busy === "repo" && pendingUrl.trim() === p.url : busy === "sample";
        return (
          <button
            key={p.id}
            type="button"
            onClick={() => onPick(p)}
            disabled={busy !== null}
            aria-pressed={active}
            title={`${p.hint}${p.url ? ` (${p.url})` : ""}`}
            className={`flex h-6 shrink-0 items-center gap-1 rounded-full border px-2 text-[11px] font-medium leading-none disabled:cursor-not-allowed ${
              active ? "border-sky-300 bg-sky-50 text-sky-800" : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
            } ${busy !== null && !loading ? "opacity-50" : ""}`}
          >
            {loading ? <IconSpinner size={11} /> : p.url ? <IconGit size={11} /> : <IconBolt size={11} />}
            <span className="2xl:hidden">{p.short}</span>
            <span className="hidden 2xl:inline">{p.label}</span>
          </button>
        );
      })}
    </div>
  );
}
