import type { ReactNode } from 'react';

/** **bold** and `code`. Everything else stays text: no links and no HTML from an AI's answer. */
export function inline(text: string): ReactNode[] {
  // Code inside bold, such as **`/login`**, is both.
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g).map((part, i) => {
    if (part.length > 4 && part.startsWith('**') && part.endsWith('**')) return <strong key={i} className="font-semibold text-slate-900">{inline(part.slice(2, -2))}</strong>;
    if (part.length > 2 && part.startsWith('`') && part.endsWith('`')) {
      return <code key={i} className="break-words rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.88em] text-slate-900">{part.slice(1, -1)}</code>;
    }
    return part;
  });
}

const BULLET = /^\s*[-*•]\s+/;
const NUMBER = /^\s*\d+[.)]\s+/;
const TITLE = /^\*\*[^*]+\*\*:?$/;

interface Item {
  text: string;
  below: string[];
}

const indent = (line: string) => line.length - line.trimStart().length;

/** Lines that stand further right belong to the item before them. */
function List({ lines }: { lines: string[] }) {
  const numbered = NUMBER.test(lines[0]);
  const first = indent(lines[0]);
  const items: Item[] = [];
  for (const line of lines) {
    const last = items[items.length - 1];
    if (last && indent(line) > first) last.below.push(line);
    else items.push({ text: line.replace(numbered && NUMBER.test(line) ? NUMBER : BULLET, ''), below: [] });
  }
  const Tag = numbered ? 'ol' : 'ul';
  return (
    <Tag start={numbered ? Number.parseInt(lines[0].trim(), 10) : undefined} className={`space-y-1 pl-5 ${numbered ? 'list-decimal' : 'list-disc'} marker:text-slate-400`}>
      {items.map((item, n) => (
        <li key={n}>
          {inline(item.text)}
          {item.below.length > 0 && (
            <div className="mt-1">
              <List lines={item.below} />
            </div>
          )}
        </li>
      ))}
    </Tag>
  );
}

/** The answer of the assistant: titles, paragraphs, lists in lists, and blocks of code. */
export function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  const lines = text.split('\n');
  let i = 0;
  const take = (fits: (line: string) => boolean) => {
    const taken: string[] = [];
    while (i < lines.length && fits(lines[i])) taken.push(lines[i++]);
    return taken;
  };
  while (i < lines.length) {
    const line = lines[i];
    const key = i;
    if (!line.trim()) {
      i++;
    } else if (line.trim().startsWith('```')) {
      i++;
      const code = take((l) => !l.trim().startsWith('```'));
      i++;
      blocks.push(<pre key={key} className="overflow-x-auto rounded-lg bg-slate-100 p-3 font-mono text-xs leading-relaxed text-slate-900">{code.join('\n')}</pre>);
    } else if (BULLET.test(line) || NUMBER.test(line)) {
      const mark = BULLET.test(line) ? BULLET : NUMBER;
      const start = indent(line);
      blocks.push(<List key={key} lines={take((l) => mark.test(l) || (indent(l) > start && (BULLET.test(l) || NUMBER.test(l))))} />);
    } else if (TITLE.test(line.trim())) {
      i++;
      blocks.push(<p key={key} className="pt-1.5">{inline(line.trim())}</p>);
    } else {
      const words = take((l) => Boolean(l.trim()) && !BULLET.test(l) && !NUMBER.test(l) && !l.trim().startsWith('```') && !TITLE.test(l.trim()));
      blocks.push(<p key={key} className="whitespace-pre-line">{inline(words.join('\n'))}</p>);
    }
  }
  return <div className="space-y-2.5 break-words text-[15px] leading-relaxed text-slate-800">{blocks}</div>;
}
