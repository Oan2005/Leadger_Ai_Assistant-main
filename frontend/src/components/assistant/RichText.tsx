import { Fragment, type ReactNode } from 'react';

/** Renders the small markdown subset the assistant produces (paragraphs, lists, headings, bold, code) without HTML injection. */

function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith('**')) out.push(<strong key={i++} className="font-semibold text-ink">{tok.slice(2, -2)}</strong>);
    else if (tok.startsWith('`')) out.push(<code key={i++} className="rounded bg-ink/[0.06] px-1 py-0.5 font-mono text-[0.9em]">{tok.slice(1, -1)}</code>);
    else out.push(<em key={i++}>{tok.slice(1, -1)}</em>);
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

type Block =
  | { kind: 'p'; lines: string[] }
  | { kind: 'ul'; items: string[] }
  | { kind: 'ol'; items: string[] }
  | { kind: 'h'; text: string };

const UL = /^\s*[-*•]\s+(.*)$/;
const OL = /^\s*\d+[.)]\s+(.*)$/;
const H = /^\s*#{1,4}\s+(.*)$/;

function parse(src: string): Block[] {
  const blocks: Block[] = [];
  for (const raw of src.replace(/\r\n/g, '\n').split('\n')) {
    const line = raw.trimEnd();
    const prev = blocks[blocks.length - 1];
    if (!line.trim()) {
      blocks.push({ kind: 'p', lines: [] });
      continue;
    }
    let m: RegExpMatchArray | null;
    if ((m = line.match(H))) blocks.push({ kind: 'h', text: m[1] });
    else if ((m = line.match(UL))) {
      if (prev?.kind === 'ul') prev.items.push(m[1]);
      else blocks.push({ kind: 'ul', items: [m[1]] });
    } else if ((m = line.match(OL))) {
      if (prev?.kind === 'ol') prev.items.push(m[1]);
      else blocks.push({ kind: 'ol', items: [m[1]] });
    } else if (prev?.kind === 'p' && prev.lines.length) prev.lines.push(line.trim());
    else blocks.push({ kind: 'p', lines: [line.trim()] });
  }
  return blocks.filter((b) => b.kind !== 'p' || b.lines.length > 0);
}

export function RichText({ text }: { text: string }) {
  return (
    <div dir="auto" className="space-y-3 text-[15px] leading-[1.65] text-ink">
      {parse(text).map((b, i) => {
        if (b.kind === 'h') return <p key={i} className="font-semibold text-ink">{inline(b.text)}</p>;
        if (b.kind === 'ul')
          return (
            <ul key={i} className="space-y-1.5 ps-5 [list-style:disc] marker:text-ink-3">
              {b.items.map((it, j) => <li key={j} className="ps-1">{inline(it)}</li>)}
            </ul>
          );
        if (b.kind === 'ol')
          return (
            <ol key={i} className="list-decimal space-y-1.5 ps-5 marker:font-mono marker:text-[13px] marker:text-ink-3">
              {b.items.map((it, j) => <li key={j} className="ps-1">{inline(it)}</li>)}
            </ol>
          );
        return (
          <p key={i}>
            {b.lines.map((l, j) => (
              <Fragment key={j}>
                {j > 0 && <br />}
                {inline(l)}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
