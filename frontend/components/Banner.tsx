import type { ReactNode } from "react";
import { IconAlert, IconInfo, IconX } from "./icons";

const TONES = {
  error: "border-rose-200 bg-rose-50 text-rose-800",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
  info: "border-sky-200 bg-sky-50 text-sky-900",
  muted: "border-slate-200 bg-slate-50 text-slate-700",
} as const;

export default function Banner({
  tone,
  title,
  children,
  action,
  onDismiss,
  className = "",
}: {
  tone: keyof typeof TONES;
  title?: string;
  children: ReactNode;
  action?: ReactNode;
  onDismiss?: () => void;
  className?: string;
}) {
  const Icon = tone === "error" || tone === "warning" ? IconAlert : IconInfo;
  return (
    <div role={tone === "error" ? "alert" : "status"} className={`flex items-start gap-2 border px-3 py-2 text-xs ${TONES[tone]} ${className}`}>
      <Icon size={14} className="mt-px shrink-0" />
      <div className="min-w-0 flex-1 leading-relaxed">
        {title && <span className="mr-1 font-semibold">{title}</span>}
        {children}
      </div>
      {action && <div className="shrink-0 whitespace-nowrap">{action}</div>}
      {onDismiss && (
        <button type="button" onClick={onDismiss} aria-label="Dismiss" className="shrink-0 rounded p-0.5 opacity-60 hover:opacity-100">
          <IconX size={14} />
        </button>
      )}
    </div>
  );
}
