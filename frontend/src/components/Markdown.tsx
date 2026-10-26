import React from 'react';

// A small Markdown renderer for docs pages: headings, lists, task lists, quotes, code blocks, tables,
// rules, bold, italic, inline code and http(s) links. It builds React elements, never raw HTML.

const INLINE_RE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*\s](?:[^*]*[^*\s])?\*(?!\*)|(?<![A-Za-z0-9])_[^_\s](?:[^_]*[^_\s])?_(?![A-Za-z0-9]))|(\[[^\]]+\]\([^)\s]+\))|(https?:\/\/[^\s<>()]+)/g;

function inline(text: string, keyPrefix: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(INLINE_RE)) {
    const start = m.index ?? 0;
    if (start > last) out.push(text.slice(last, start));
    const key = `${keyPrefix}-${i++}`;
    const [token] = m;
    if (m[1]) {
      out.push(<code key={key} className="px-1 py-0.5 rounded bg-dark-900 border border-dark-600 text-[0.85em] text-cyan-300">{token.slice(1, -1)}</code>);
    } else if (m[2]) {
      out.push(<strong key={key} className="font-semibold text-white">{inline(token.slice(2, -2), key)}</strong>);
    } else if (m[3]) {
      out.push(<em key={key}>{inline(token.slice(1, -1), key)}</em>);
    } else if (m[4]) {
      const split = token.indexOf('](');
      const label = token.slice(1, split);
      const href = token.slice(split + 2, -1);
      out.push(
        /^https?:\/\//i.test(href) ? (
          <a key={key} href={href} target="_blank" rel="noreferrer" className="text-cyan-400 hover:underline">
            {label}
          </a>
        ) : (
          label
        )
      );
    } else {
      out.push(
        <a key={key} href={token} target="_blank" rel="noreferrer" className="text-cyan-400 hover:underline break-all">
          {token}
        </a>
      );
    }
    last = start + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const HEADING_CLASSES = [
  'text-xl font-bold text-white mt-5 mb-2',
  'text-lg font-semibold text-white mt-5 mb-2',
  'text-base font-semibold text-white mt-4 mb-1.5',
  'text-sm font-semibold text-gray-100 mt-3 mb-1',
];

const splitRow = (line: string) =>
  line
    .trim()
    .replace(/^\||\|$/g, '')
    .split(/(?<!\\)\|/)
    .map((c) => c.trim().replace(/\\\|/g, '|'));

export const Markdown: React.FC<{ text: string; className?: string }> = ({ text, className }) => {
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let k = 0;

  while (i < lines.length) {
    const line = lines[i];
    const key = `b${k++}`;

    if (/^\s*(```|~~~)/.test(line)) {
      const fence = line.trim().slice(0, 3);
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(fence)) body.push(lines[i++]);
      i++;
      blocks.push(
        <pre key={key} className="my-3 p-3 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 overflow-x-auto">
          <code>{body.join('\n')}</code>
        </pre>
      );
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      const level = Math.min(heading[1].length, 4);
      const Tag = `h${level}` as 'h1';
      blocks.push(<Tag key={key} className={HEADING_CLASSES[level - 1]}>{inline(heading[2], key)}</Tag>);
      i++;
      continue;
    }

    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      blocks.push(<hr key={key} className="my-4 border-dark-600" />);
      i++;
      continue;
    }

    if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {
      const head = splitRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(splitRow(lines[i++]));
      blocks.push(
        <div key={key} className="my-3 overflow-x-auto">
          <table className="text-xs border-collapse">
            <thead>
              <tr>
                {head.map((c, j) => (
                  <th key={j} className="px-2 py-1 border border-dark-600 bg-dark-900 text-left text-gray-200 font-semibold">
                    {inline(c, `${key}h${j}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>
                  {head.map((_, j) => (
                    <td key={j} className="px-2 py-1 border border-dark-600 text-gray-300">
                      {inline(r[j] ?? '', `${key}r${ri}c${j}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    if (/^\s*>/.test(line)) {
      const body: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ''));
      blocks.push(
        <blockquote key={key} className="my-3 pl-3 border-l-2 border-cyan-500/50 text-gray-400">
          <Markdown text={body.join('\n')} />
        </blockquote>
      );
      continue;
    }

    const listItem = /^\s*([-*+]|\d+[.)])\s+/;
    if (listItem.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const items: string[] = [];
      while (i < lines.length && listItem.test(lines[i])) {
        let item = lines[i++].replace(listItem, '');
        // Indented continuation lines belong to the item.
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !listItem.test(lines[i])) item += ' ' + lines[i++].trim();
        items.push(item);
      }
      const ListTag = ordered ? 'ol' : 'ul';
      blocks.push(
        <ListTag key={key} className={`my-2 pl-5 space-y-1 ${ordered ? 'list-decimal' : 'list-disc'}`}>
          {items.map((item, j) => {
            const task = /^\[( |x|X)\]\s+(.*)$/.exec(item);
            return task ? (
              <li key={j} className="list-none -ml-5 flex items-start gap-2">
                <input type="checkbox" checked={task[1] !== ' '} readOnly className="mt-1 accent-cyan-500" />
                <span>{inline(task[2], `${key}-${j}`)}</span>
              </li>
            ) : (
              <li key={j}>{inline(item, `${key}-${j}`)}</li>
            );
          })}
        </ListTag>
      );
      continue;
    }

    if (!line.trim()) {
      i++;
      continue;
    }

    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,6}\s|\s*(```|~~~)|\s*>|\s*([-*+]|\d+[.)])\s+)/.test(lines[i])
    ) {
      para.push(lines[i++]);
    }
    if (!para.length) {
      // A line that only looked like the start of another block (e.g. a lone table row).
      para.push(lines[i++]);
    }
    blocks.push(
      <p key={key} className="my-2 leading-relaxed">
        {para.flatMap((p, j) => (j ? [<br key={`${key}br${j}`} />, ...inline(p, `${key}-${j}`)] : inline(p, `${key}-${j}`)))}
      </p>
    );
  }

  return <div className={`text-sm text-gray-300 ${className ?? ''}`}>{blocks}</div>;
};
