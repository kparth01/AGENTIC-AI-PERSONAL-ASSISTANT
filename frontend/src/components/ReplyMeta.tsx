import Box from '@mui/material/Box';
import Link from '@mui/material/Link';
import Typography from '@mui/material/Typography';
import Button from '@mui/material/Button';
import DownloadIcon from '@mui/icons-material/Download';
import { useState } from 'react';
import { downloadFile, errorText } from '../api';
import { GeneratedFile, Source, Usage } from '../types/models';

const size = (n: number) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

function Downloads({ files }: { files: GeneratedFile[] }) {
  const [error, setError] = useState('');
  return (
    <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, mb: 1 }}>
      {files.map((f) => (
        <Button key={f.id} size="small" variant="outlined" startIcon={<DownloadIcon />}
          onClick={() => downloadFile(f).catch((err) => setError(errorText(err, 'Download failed')))}
          sx={{ textTransform: 'none', bgcolor: '#fff' }}>
          {f.name} · {size(f.size)}
        </Button>
      ))}
      {error && <Typography variant="caption" sx={{ color: 'error.main', width: '100%' }}>{error}</Typography>}
    </Box>
  );
}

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
export default function ReplyMeta({ sources, usage, files }: { sources?: Source[], usage?: Usage, files?: GeneratedFile[] }) {
  if (!sources?.length && !usage && !files?.length) return null;
  const searchOnly = sources?.length && sources.every((s) => s.kind === 'search');
  return (
    <Box sx={{ mt: 1, pt: 1, borderTop: '1px solid rgba(0,0,0,0.12)', textAlign: 'left' }}>
      {files && files.length > 0 && <Downloads files={files} />}
      {sources && sources.length > 0 && (
        <>
          <Typography variant="caption" sx={{ fontWeight: 600, display: 'block' }}>
            {searchOnly ? 'Search results' : 'Sources'}
          </Typography>
          {sources.map((s, i) => (
            <Typography key={i} variant="caption" sx={{ display: 'block', wordBreak: 'break-all' }}>
              {i + 1}.{' '}
              {s.kind === 'doc'
                ? <>{s.title} <Box component="span" sx={{ color: 'text.secondary' }}>[your document]</Box></>
                : <Link href={s.url} target="_blank" rel="noopener noreferrer">{s.title || s.url}</Link>}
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
