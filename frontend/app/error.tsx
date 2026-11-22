"use client"; // Error boundaries must be Client Components

import { useEffect } from "react";

/** Last-resort boundary: an unexpected render error shows a recoverable message instead of a blank page. */
export default function WorkbenchError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="flex h-full items-center justify-center bg-slate-100 p-6">
      <div role="alert" className="max-w-md rounded-xl border border-rose-200 bg-white p-6 text-center shadow-sm">
        <h1 className="text-sm font-semibold text-slate-900">LegacyLens hit an unexpected error</h1>
        <p className="mt-1 text-xs text-slate-500">
          {error instanceof Error ? error.message : "Something went wrong while rendering the workbench."}
        </p>
        <div className="mt-4 flex justify-center gap-2">
          <button type="button" onClick={() => retry()} className="h-8 rounded-md bg-sky-600 px-3 text-xs font-semibold text-white hover:bg-sky-700">
            Try again
          </button>
          {/* Full reload (not client navigation) so all in-memory state is discarded. */}
          <button
            type="button"
            onClick={() => window.location.replace(new URL("/", window.location.href).href)}
            className="flex h-8 items-center rounded-md border border-slate-200 px-3 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Reload workbench
          </button>
        </div>
      </div>
    </div>
  );
}
