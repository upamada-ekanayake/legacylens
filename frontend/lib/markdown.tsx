import { Fragment, type ReactNode } from "react";

/**
 * Tiny, safe markdown subset for LLM answers: paragraphs, bullet/numbered lists,
 * `inline code`, **bold**, *italic* and _italic_ (nested code/emphasis inside bold or italic is rendered too).
 * Underscore italics need a non-word character on both sides, so snake_case names are left alone.
 * Renders React nodes only (no HTML injection).
 */
type CodeLink = { linkable: Set<string>; onClick: (id: string) => void } | undefined;

function renderInline(text: string, keyPrefix: string, link: CodeLink): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*|(?<!\w)_(?=\S)[^_]+(?<=\S)_(?!\w))/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let i = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const token = match[0];
    const key = `${keyPrefix}-${i++}`;
    if (token.startsWith("`")) {
      const code = token.slice(1, -1);
      parts.push(
        link?.linkable.has(code) ? (
          <button
            key={key}
            type="button"
            onClick={() => link.onClick(code)}
            className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.85em] text-sky-700 hover:bg-sky-100"
            title={`Select ${code} in the graph`}
          >
            {code}
          </button>
        ) : (
          <code key={key} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.85em] text-slate-800">
            {code}
          </code>
        ),
      );
    } else if (token.startsWith("**")) {
      parts.push(
        <strong key={key} className="font-semibold text-slate-900">
          {renderInline(token.slice(2, -2), key, link)}
        </strong>,
      );
    } else {
      parts.push(<em key={key}>{renderInline(token.slice(1, -1), key, link)}</em>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

/** Code spans that exactly match an id in `linkable` become buttons that call `onCodeClick`. */
export function Markdown({
  text,
  linkable,
  onCodeClick,
}: {
  text: string;
  linkable?: Set<string>;
  onCodeClick?: (id: string) => void;
}) {
  const link: CodeLink = linkable && onCodeClick ? { linkable, onClick: onCodeClick } : undefined;
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let paragraph: string[] = [];

  const flushParagraph = () => {
    if (paragraph.length) {
      const k = `p${blocks.length}`;
      blocks.push(
        <p key={k} className="leading-relaxed">
          {renderInline(paragraph.join(" "), k, link)}
        </p>,
      );
      paragraph = [];
    }
  };
  const flushList = () => {
    if (list) {
      const k = `l${blocks.length}`;
      const items = list.items.map((item, idx) => (
        <li key={`${k}-${idx}`} className="leading-relaxed">
          {renderInline(item, `${k}-${idx}`, link)}
        </li>
      ));
      blocks.push(
        list.ordered ? (
          <ol key={k} className="list-decimal space-y-1 pl-5">
            {items}
          </ol>
        ) : (
          <ul key={k} className="list-disc space-y-1 pl-5">
            {items}
          </ul>
        ),
      );
      list = null;
    }
  };

  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trimEnd();
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (bullet || numbered) {
      flushParagraph();
      const ordered = Boolean(numbered);
      if (!list || list.ordered !== ordered) {
        flushList();
        list = { ordered, items: [] };
      }
      list.items.push((bullet ?? numbered)![1]);
    } else if (!line.trim()) {
      flushParagraph();
      flushList();
    } else {
      flushList();
      paragraph.push(line.replace(/^#+\s*/, ""));
    }
  }
  flushParagraph();
  flushList();
  return <Fragment>{blocks}</Fragment>;
}
