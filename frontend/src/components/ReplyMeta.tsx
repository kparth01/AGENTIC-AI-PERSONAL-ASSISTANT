import Box from '@mui/material/Box';
import Link from '@mui/material/Link';
import Typography from '@mui/material/Typography';
import { Source, Usage } from '../types/models';

const k = (n = 0) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);
const plural = (n: number, word: string, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;

export function usageLine(u: Usage) {
  const parts = [
    `${k(u.input_tokens)} in${u.cache_read_tokens ? ` (${k(u.cache_read_tokens)} cached)` : ''}`,
    `${k(u.output_tokens)} out`,
    plural(u.model_calls || 0, 'model call'),
  ];
  const web = [];
  if (u.web_searches) web.push(`${plural(u.web_searches, 'search', 'searches')} (~${k(u.search_result_tokens)} tokens)`);
  if (u.pages_read) web.push(`${plural(u.pages_read, 'page')} read (~${k(u.page_tokens)} tokens)`);
  return `Tokens: ${parts.join(' · ')}${web.length ? ` · web: ${web.join(', ')}` : ''}`;
}

// Sources and token spend shown under each assistant reply.
export default function ReplyMeta({ sources, usage }: { sources?: Source[], usage?: Usage }) {
  if (!sources?.length && !usage) return null;
  const searchOnly = sources?.length && sources.every((s) => s.kind === 'search');
  return (
    <Box sx={{ mt: 1, pt: 1, borderTop: '1px solid rgba(0,0,0,0.12)', textAlign: 'left' }}>
      {sources && sources.length > 0 && (
        <>
          <Typography variant="caption" sx={{ fontWeight: 600, display: 'block' }}>
            {searchOnly ? 'Search results' : 'Sources'}
          </Typography>
          {sources.map((s, i) => (
            <Typography key={i} variant="caption" sx={{ display: 'block', wordBreak: 'break-all' }}>
              {i + 1}.{' '}
              <Link href={s.url} target="_blank" rel="noopener noreferrer">{s.title || s.url}</Link>
              {s.kind === 'pdf' ? ' [PDF]' : ''}
              {s.tokens ? ` · ~${k(s.tokens)} tokens` : ''}
            </Typography>
          ))}
        </>
      )}
      {usage && (
        <Typography variant="caption" sx={{ display: 'block', color: 'text.secondary', mt: 0.5 }}>
          {usageLine(usage)}
        </Typography>
      )}
    </Box>
  );
}
