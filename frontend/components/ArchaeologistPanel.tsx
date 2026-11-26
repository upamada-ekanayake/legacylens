"use client";

import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type FormEvent, type KeyboardEvent } from "react";
import { Markdown } from "@/lib/markdown";
import { whatBreaksQuestion } from "@/lib/questions";
import {
  getRecognitionCtor,
  hasSpeechSynthesis,
  recognitionErrorMessage,
  toSpeakableText,
  type SpeechRecognitionLike,
} from "@/lib/speech";
import type { AskResponse, GraphPayload } from "@/lib/types";
import Banner from "./Banner";
import { IconChevronDown, IconMic, IconSend, IconSparkle, IconSpeaker, IconSpinner, IconStop, IconTrash } from "./icons";

export const NO_KEY_BANNER = "AI Q&A unavailable — no API key configured.";
const MAX_QUESTION = 1000;

export type ChatMessage =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; response: AskResponse; elapsedMs: number }
  | { id: number; role: "error"; text: string };

interface Props {
  graph: GraphPayload | null;
  selectedId: string | null;
  aiState: "checking" | "available" | "unavailable" | "offline";
  onRecheck: () => void;
  draft: string;
  onDraftChange: (value: string) => void;
  messages: ChatMessage[];
  asking: boolean;
  askStartedAt: number;
  onAsk: (question: string) => Promise<{ response: AskResponse; messageId: number } | null>;
  onClear: () => void;
  /** Cited file clicked: select it on the graph, run impact, open its inspector. */
  onCiteFile: (id: string) => void;
  /** Cited symbol clicked: select its file and highlight its line in the source preview. */
  onCiteSymbol: (fileId: string, name: string) => void;
}

const noopSubscribe = () => () => {};

interface Diagnostic {
  label: string;
  question: (selectedId: string | null) => string;
  needsSelection?: boolean;
}

/** Fixed wording so repeats hit the backend answer cache. */
const DIAGNOSTICS: Diagnostic[] = [
  {
    label: "What breaks if I change this file?",
    question: (id) => whatBreaksQuestion(id ?? ""),
    needsSelection: true,
  },
  {
    label: "How do I break circular cycles?",
    question: () => "How do I break the circular dependencies in this codebase? For each cycle, name the import to cut or move.",
  },
  {
    label: "Dependency-first order",
    question: () => "What is a dependency-first refactoring order for this codebase, starting from files with no in-repo dependencies?",
  },
];

export default function ArchaeologistPanel({
  graph,
  selectedId,
  aiState,
  onRecheck,
  draft,
  onDraftChange,
  messages,
  asking,
  askStartedAt,
  onAsk,
  onClear,
  onCiteFile,
  onCiteSymbol,
}: Props) {
  const micSupported = useSyncExternalStore(noopSubscribe, () => getRecognitionCtor() !== null, () => false);
  const ttsSupported = useSyncExternalStore(noopSubscribe, hasSpeechSynthesis, () => false);
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState<string | null>(null);
  const [autoSpeak, setAutoSpeak] = useState(false);
  const [speakingId, setSpeakingId] = useState<number | null>(null);
  const [now, setNow] = useState(0);
  const recognition = useRef<SpeechRecognitionLike | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  const unavailable = aiState === "unavailable";
  // Code spans in answers become links only when they exactly match a parsed file id, or a symbol
  // name defined in exactly one file (ambiguous names stay plain text).
  const citations = useMemo(() => {
    const files = new Set(graph?.nodes.map((n) => n.id) ?? []);
    const owners = new Map<string, string | null>();
    for (const n of graph?.nodes ?? []) {
      for (const s of n.symbols ?? []) owners.set(s.name, owners.has(s.name) && owners.get(s.name) !== n.id ? null : n.id);
    }
    const symbols = new Map([...owners].filter((entry): entry is [string, string] => entry[1] !== null && !files.has(entry[0])));
    return { files, symbols, linkable: new Set([...files, ...symbols.keys()]) };
  }, [graph]);
  const cite = (code: string) => {
    if (citations.files.has(code)) onCiteFile(code);
    else {
      const owner = citations.symbols.get(code);
      if (owner) onCiteSymbol(owner, code);
    }
  };

  // elapsed-time ticker while the multi-agent request runs
  useEffect(() => {
    if (!asking) return;
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, [asking]);
  const elapsed = asking && now > askStartedAt ? (now - askStartedAt) / 1000 : 0;

  // Keep the newest exchange in view. When an answer arrives, align its question with the top so a
  // long answer is read from its first line instead of being scrolled past.
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const questions = el.querySelectorAll<HTMLElement>("[data-user-message]");
    const lastQuestion = questions[questions.length - 1];
    const answered = !asking && messages.length > 0 && messages[messages.length - 1].role !== "user";
    const top = answered && lastQuestion ? Math.min(lastQuestion.offsetTop - 16, el.scrollHeight) : el.scrollHeight;
    el.scrollTo({ top, behavior: "smooth" });
  }, [messages, asking]);

  // stop audio when the panel unmounts (the ref holds whichever session is live at that time)
  useEffect(() => {
    const live = recognition;
    return () => {
      live.current?.abort();
      if (hasSpeechSynthesis()) window.speechSynthesis.cancel();
    };
  }, []);

  const speak = (id: number, text: string) => {
    if (!hasSpeechSynthesis()) return;
    window.speechSynthesis.cancel();
    if (speakingId === id) {
      setSpeakingId(null);
      return;
    }
    const utterance = new SpeechSynthesisUtterance(toSpeakableText(text));
    utterance.rate = 1.05;
    utterance.onend = () => setSpeakingId((cur) => (cur === id ? null : cur));
    utterance.onerror = () => setSpeakingId((cur) => (cur === id ? null : cur));
    setSpeakingId(id);
    window.speechSynthesis.speak(utterance);
  };

  const submit = async (text: string) => {
    const question = text.trim().slice(0, MAX_QUESTION);
    if (!question || asking || unavailable) return;
    onDraftChange("");
    const res = await onAsk(question);
    if (res && autoSpeak && res.response.available && !res.response.error) speak(res.messageId, res.response.answer);
  };

  // Recognition callbacks outlive renders; route them to the latest submit.
  const latestSubmit = useRef(submit);
  useEffect(() => {
    latestSubmit.current = submit;
  });

  const toggleMic = () => {
    if (listening) {
      recognition.current?.stop();
      return;
    }
    const Ctor = getRecognitionCtor();
    if (!Ctor) return;
    const rec = new Ctor();
    rec.lang = "en-US";
    rec.continuous = false;
    rec.interimResults = true;
    rec.onresult = (event) => {
      let transcript = "";
      let final = false;
      for (let i = 0; i < event.results.length; i++) {
        transcript += event.results[i][0]?.transcript ?? "";
        if (event.results[i].isFinal) final = true;
      }
      onDraftChange(transcript);
      if (final) void latestSubmit.current(transcript);
    };
    rec.onerror = (event) => setVoiceNote(recognitionErrorMessage(event.error) || null);
    rec.onend = () => setListening(false);
    recognition.current = rec;
    setVoiceNote(null);
    try {
      rec.start();
      setListening(true);
    } catch {
      setVoiceNote("Voice input could not start. You can keep typing your question.");
    }
  };

  const onFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submit(draft);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit(draft);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      {unavailable && (
        <Banner
          tone="warning"
          className="border-x-0 border-t-0"
          action={
            <button type="button" onClick={onRecheck} className="font-semibold underline">
              Re-check
            </button>
          }
        >
          <b>{NO_KEY_BANNER}</b> <span className="opacity-80">Graph and blast-radius features keep working.</span>
        </Banner>
      )}

      <div ref={scroller} className="relative min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
        {messages.length === 0 && !asking && (
          <div className="space-y-3">
            <div className="rounded-lg border border-violet-200 bg-violet-50/60 p-3 text-xs text-violet-900">
              <p className="mb-1 flex items-center gap-1.5 font-semibold">
                <IconSparkle size={14} /> Archaeologist AI
              </p>
              Architecture and Dependency agents read the parsed graph in parallel, then a Narrative agent writes a grounded answer that
              cites only files that exist in the graph.
            </div>
            {!graph && <p className="text-xs text-slate-500">No codebase loaded: questions will use the bundled sample project.</p>}
            <p className="text-xs text-slate-500">
              Pick a diagnostic below or type a question. Click a cited file or symbol in an answer to jump to it in the graph and source.
            </p>
          </div>
        )}

        {messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} data-user-message className="flex justify-end">
              <p className="max-w-[85%] rounded-2xl rounded-br-sm bg-sky-600 px-3 py-2 text-xs whitespace-pre-wrap break-words text-white">{m.text}</p>
            </div>
          ) : m.role === "error" ? (
            <div key={m.id} role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
              {m.text}
            </div>
          ) : (
            <AssistantMessage
              key={m.id}
              response={m.response}
              elapsedMs={m.elapsedMs}
              linkable={citations.linkable}
              onCite={cite}
              onCiteFile={onCiteFile}
              ttsSupported={ttsSupported}
              speaking={speakingId === m.id}
              onSpeak={() => speak(m.id, m.response.answer)}
            />
          ),
        )}

        {asking && (
          <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs text-slate-600" aria-live="polite">
            <p className="mb-2 flex items-center gap-2 font-medium text-slate-800">
              <IconSpinner size={14} className="text-violet-500" />
              Agents are reading the graph…
              <span className="ml-auto font-mono tabular-nums text-slate-400">{elapsed.toFixed(1)}s</span>
            </p>
            <ol className="space-y-1 text-[11px] text-slate-500">
              <li>1. Architecture + Dependency agents (parallel)</li>
              <li>2. Narrative agent writes the cited answer</li>
            </ol>
            <div className="mt-2 h-1 overflow-hidden rounded-full bg-slate-100">
              <div className="h-full w-1/3 animate-[ll-progress_1.4s_ease-in-out_infinite] rounded-full bg-violet-400" />
            </div>
            <p className="mt-1.5 text-[11px] text-slate-400">Three LLM calls; usually a few seconds. If the provider is rate-limited, a graph-only answer is returned instead.</p>
          </div>
        )}
      </div>

      <form onSubmit={onFormSubmit} className="shrink-0 border-t border-slate-200 bg-white p-3">
        <div className="mb-2 flex flex-wrap gap-1.5" role="group" aria-label="Diagnostic prompts">
          {DIAGNOSTICS.map((d) => {
            const blocked = d.needsSelection && !selectedId;
            return (
              <button
                key={d.label}
                type="button"
                disabled={unavailable || asking || blocked}
                onClick={() => {
                  const q = d.question(selectedId);
                  onDraftChange(q);
                  void submit(q);
                }}
                title={blocked ? "Select a file in the graph first" : d.question(selectedId)}
                className="whitespace-nowrap rounded-full border border-violet-200 bg-violet-50 px-2.5 py-1 text-[11px] font-medium leading-none text-violet-700 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {d.label}
              </button>
            );
          })}
        </div>
        <div className="flex items-end gap-2">
          <label className="min-w-0 flex-1">
            <span className="sr-only">Ask about the codebase</span>
            <textarea
              value={draft}
              onChange={(e) => onDraftChange(e.target.value.slice(0, MAX_QUESTION))}
              onKeyDown={onKeyDown}
              rows={2}
              disabled={unavailable}
              placeholder={
                unavailable ? "AI Q&A is unavailable. Graph tools still work." : listening ? "Listening…" : "Ask about architecture, impact or cycles…"
              }
              className="block max-h-32 min-h-[44px] w-full resize-y rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 disabled:bg-slate-50"
            />
          </label>
          {micSupported && (
            <button
              type="button"
              onClick={toggleMic}
              disabled={unavailable || asking}
              aria-pressed={listening}
              title={listening ? "Stop listening" : "Ask by voice"}
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border disabled:opacity-40 ${
                listening ? "animate-pulse border-rose-300 bg-rose-50 text-rose-600" : "border-slate-200 text-slate-600 hover:bg-slate-50"
              }`}
            >
              {listening ? <IconStop size={15} /> : <IconMic size={15} />}
            </button>
          )}
          <button
            type="submit"
            disabled={!draft.trim() || asking || unavailable}
            title="Send (Enter)"
            className="flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-violet-600 px-3 text-xs font-semibold text-white hover:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {asking ? <IconSpinner size={14} /> : <IconSend size={14} />}
            <span className="hidden sm:inline">Ask</span>
          </button>
        </div>
        <div className="mt-2 flex items-center gap-3 text-[11px] text-slate-500 whitespace-nowrap">
          {micSupported ? (
            <span className="flex items-center gap-1">
              <IconMic size={12} /> {listening ? "Listening…" : "Voice input ready"}
            </span>
          ) : (
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-500" title="This browser has no Web Speech recognition. Text chat works normally.">
              Voice unavailable
            </span>
          )}
          {ttsSupported && (
            <label className="flex cursor-pointer items-center gap-1">
              <input type="checkbox" checked={autoSpeak} onChange={(e) => setAutoSpeak(e.target.checked)} className="h-3 w-3 accent-violet-600" />
              Read answers aloud
            </label>
          )}
          <span className="ml-auto flex items-center gap-2">
            <span className="tabular-nums text-slate-400">
              {draft.length}/{MAX_QUESTION}
            </span>
            {messages.length > 0 && (
              <button type="button" onClick={onClear} className="flex items-center gap-1 hover:text-slate-800" title="Clear conversation">
                <IconTrash size={12} /> Clear
              </button>
            )}
          </span>
        </div>
        {voiceNote && <p className="mt-1.5 text-[11px] text-slate-500">{voiceNote}</p>}
      </form>
    </div>
  );
}

function AssistantMessage({
  response,
  elapsedMs,
  linkable,
  onCite,
  onCiteFile,
  ttsSupported,
  speaking,
  onSpeak,
}: {
  response: AskResponse;
  elapsedMs: number;
  linkable: Set<string>;
  onCite: (code: string) => void;
  onCiteFile: (id: string) => void;
  ttsSupported: boolean;
  speaking: boolean;
  onSpeak: () => void;
}) {
  if (!response.available) {
    return <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">{NO_KEY_BANNER}</div>;
  }
  if (response.error) {
    return (
      <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
        {response.answer}
      </div>
    );
  }
  return (
    <div className="rounded-2xl rounded-bl-sm border border-slate-200 bg-white p-3 text-xs text-slate-700 shadow-sm">
      <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold text-violet-700">
        <IconSparkle size={12} /> Archaeologist
        <span className="font-normal text-slate-400">· {(elapsedMs / 1000).toFixed(1)}s</span>
        {response.fallback && (
          <span
            className="whitespace-nowrap rounded bg-amber-50 px-1.5 py-px text-[10px] font-semibold text-amber-800 ring-1 ring-inset ring-amber-200"
            title="The AI provider was rate-limited or timed out, so this answer was computed directly from the parsed graph (no LLM). Not cached: asking again retries the AI."
          >
            graph-only fallback
          </span>
        )}
        {response.agent_trace?.[0]?.startsWith("cache: hit") && (
          <span className="rounded bg-emerald-50 px-1.5 py-px text-[10px] font-semibold text-emerald-700" title={response.agent_trace[0]}>
            cached
          </span>
        )}
        {ttsSupported && (
          <button
            type="button"
            onClick={onSpeak}
            className="ml-auto flex items-center gap-1 rounded px-1.5 py-0.5 font-normal text-slate-500 hover:bg-slate-100"
            title={speaking ? "Stop reading" : "Read aloud"}
          >
            {speaking ? <IconStop size={12} /> : <IconSpeaker size={12} />}
            {speaking ? "Stop" : "Listen"}
          </button>
        )}
      </div>
      <div className="space-y-2">
        <Markdown text={response.answer} linkable={linkable} onCodeClick={onCite} />
      </div>
      {response.referenced_nodes.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2">
          <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">Cited files</span>
          {response.referenced_nodes.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => onCiteFile(id)}
              className="max-w-full truncate rounded-full bg-sky-50 px-2 py-0.5 font-mono text-[10px] text-sky-700 ring-1 ring-sky-200 hover:bg-sky-100"
              title={`Select ${id}, trace its blast radius and open the inspector`}
            >
              {id}
            </button>
          ))}
        </div>
      )}
      {response.agent_trace && response.agent_trace.length > 0 && (
        <details className="group mt-2">
          <summary className="flex cursor-pointer list-none items-center gap-1 text-[11px] text-slate-400 hover:text-slate-600">
            <IconChevronDown size={12} className="transition-transform group-open:rotate-180" />
            Agent trace ({response.agent_trace.length} steps)
          </summary>
          <ol className="mt-1 space-y-0.5 rounded-md bg-slate-50 p-2 font-mono text-[10px] text-slate-600">
            {response.agent_trace.map((step, i) => (
              <li key={i} className="break-words">
                {step}
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  );
}
