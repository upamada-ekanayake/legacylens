"use client";

import { useState } from "react";
import { saveReport } from "@/lib/api";
import type { GraphPayload } from "@/lib/types";

const HEX_SHA = /^[0-9a-f]{40}$/i;

/** Name a saved snapshot and put ?report=<name> in the address bar. Link-based, no accounts. */
export default function SaveReportDialog({ graph, onClose }: { graph: GraphPayload; onClose: () => void }) {
  const suggested = `${graph.repo_name.replace(/[^A-Za-z0-9._ -]/g, "-")}-${(graph.ref ?? "").slice(0, 7) || "snapshot"}`;
  const [name, setName] = useState(suggested);
  const [sha, setSha] = useState(graph.ref && HEX_SHA.test(graph.ref) ? graph.ref : "");
  const [isPublic, setIsPublic] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const submit = async () => {
    if (!name.trim() || !sha.trim()) {
      setMessage("A report name and a commit SHA are needed.");
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      await saveReport({ commit_sha: sha.trim(), report_name: name.trim(), is_public: isPublic });
      const url = new URL(window.location.href);
      url.searchParams.set("report", name.trim());
      window.history.pushState(window.history.state, "", url);
      setSaved(true);
    } catch (err) {
      const status = (err as { status?: number }).status;
      setMessage(
        status === 404
          ? "No saved analysis for that commit SHA on this server."
          : status === 409
            ? "That report name is already used. Pick another name."
            : status === 503
              ? "Saved reports need the server database, which is not configured."
              : err instanceof Error
                ? err.message
                : "The report could not be saved.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4" role="dialog" aria-modal="true" aria-labelledby="save-report-title">
      <div className="w-full max-w-sm rounded-xl bg-white p-4 shadow-xl">
        <h2 id="save-report-title" className="text-sm font-semibold text-slate-900">Save report</h2>
        <p className="mt-1 text-[11px] text-slate-500">Anyone with the link can open a public report. Do not share sensitive code.</p>
        <label className="mt-3 block text-[11px] font-medium text-slate-700" htmlFor="report-name">Report name</label>
        <input id="report-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} className="mt-1 h-8 w-full rounded-md border border-slate-300 px-2 font-mono text-xs" />
        <label className="mt-2 block text-[11px] font-medium text-slate-700" htmlFor="report-sha">Commit SHA of the saved analysis</label>
        <input id="report-sha" value={sha} onChange={(e) => setSha(e.target.value)} placeholder="40 character commit SHA" className="mt-1 h-8 w-full rounded-md border border-slate-300 px-2 font-mono text-xs" />
        <label className="mt-3 flex items-center gap-2 text-[11px] text-slate-700">
          <input type="checkbox" checked={isPublic} onChange={(e) => setIsPublic(e.target.checked)} />
          Public: anyone with the link can read it
        </label>
        {message && <p role="status" className="mt-2 rounded-md border border-amber-200 bg-amber-50 px-2 py-1.5 text-[11px] text-amber-900">{message}</p>}
        {saved && <p role="status" className="mt-2 rounded-md border border-emerald-200 bg-emerald-50 px-2 py-1.5 text-[11px] font-semibold text-emerald-800">Report saved! The link is in the address bar.</p>}
        <div className="mt-3 flex justify-end gap-2">
          <button type="button" onClick={onClose} className="h-8 rounded-md border border-slate-200 px-3 text-xs text-slate-700 hover:bg-slate-50">Close</button>
          <button type="button" onClick={() => void submit()} disabled={busy} className="h-8 rounded-md bg-sky-600 px-3 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-60">
            {busy ? "Saving…" : "Save report"}
          </button>
        </div>
      </div>
    </div>
  );
}
