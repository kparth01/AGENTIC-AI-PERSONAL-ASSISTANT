import { Fragment, ReactNode } from 'react';

// A small, safe Markdown renderer for replies: builds React elements, never injects HTML.
// Covers what the assistant writes: paragraphs, headings, lists, quotes, code blocks, inline code,
// bold, italics and links.

const INLINE = /(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

function safeHref(url: string) {
  return /^(https?:|mailto:)/i.test(url) ? url : undefined;
}

function inline(text: string, keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const match of text.matchAll(INLINE)) {
    const token = match[0];
    const start = match.index ?? 0;
    if (start > last) out.push(text.slice(last, start));
    const key = `${keyBase}-${i++}`;
    if (token.startsWith('`')) {
      out.push(<code key={key}>{token.slice(1, -1)}</code>);
    } else if (token.startsWith('**') || token.startsWith('__')) {
      out.push(<strong key={key}>{inline(token.slice(2, -2), key)}</strong>);
    } else if (token.startsWith('*')) {
      out.push(<em key={key}>{inline(token.slice(1, -1), key)}</em>);
    } else if (token.startsWith('[')) {
      const label = token.slice(1, token.indexOf(']('));
      const href = safeHref(token.slice(token.indexOf('](') + 2, -1));
      out.push(href ? <a key={key} href={href} target="_blank" rel="noopener noreferrer">{label}</a> : label);
    } else {
      out.push(<a key={key} href={token} target="_blank" rel="noopener noreferrer">{token}</a>);
    }
    last = start + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function withBreaks(lines: string[], keyBase: string): ReactNode[] {
  return lines.flatMap((line, i) => (i === 0 ? inline(line, `${keyBase}-${i}`)
    : [<br key={`${keyBase}-br${i}`} />, ...inline(line, `${keyBase}-${i}`)]));
}

export default function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let i = 0;
  let b = 0;
  const isList = (l: string) => /^\s*([-*+]|\d+[.)])\s+/.test(l);

  while (i < lines.length) {
    const line = lines[i];
    const key = `b${b++}`;
    if (/^\s*```/.test(line)) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
      i++;
      blocks.push(<pre key={key}><code>{body.join('\n')}</code></pre>);
    } else if (/^#{1,6}\s/.test(line)) {
      const level = Math.min(4, line.match(/^#+/)![0].length);
      const content = inline(line.replace(/^#+\s*/, ''), key);
      blocks.push(level === 1 ? <h1 key={key}>{content}</h1> : level === 2 ? <h2 key={key}>{content}</h2>
        : level === 3 ? <h3 key={key}>{content}</h3> : <h4 key={key}>{content}</h4>);
      i++;
    } else if (/^\s*>/.test(line)) {
      const body: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ''));
      blocks.push(<blockquote key={key}>{withBreaks(body, key)}</blockquote>);
    } else if (isList(line)) {
      const ordered = /^\s*\d+[.)]/.test(line);
      const items: string[][] = [];
      while (i < lines.length && (isList(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && items.length))) {
        if (isList(lines[i])) items.push([lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, '')]);
        else items[items.length - 1].push(lines[i].trim());
        i++;
      }
      const children = items.map((item, n) => <li key={n}>{withBreaks(item, `${key}-${n}`)}</li>);
      blocks.push(ordered ? <ol key={key}>{children}</ol> : <ul key={key}>{children}</ul>);
    } else if (!line.trim()) {
      i++;
    } else {
      const body: string[] = [];
      while (i < lines.length && lines[i].trim() && !/^\s*(```|>|#{1,6}\s)/.test(lines[i]) && !isList(lines[i])) {
        body.push(lines[i++]);
      }
      blocks.push(<p key={key}>{withBreaks(body, key)}</p>);
    }
  }
  return <div className="md"><Fragment>{blocks}</Fragment></div>;
}
