import { useEffect, useRef, useState, ReactNode } from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import IconButton from '@mui/material/IconButton';
import Tooltip from '@mui/material/Tooltip';
import Chip from '@mui/material/Chip';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import CheckIcon from '@mui/icons-material/Check';
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesome';
import InsertDriveFileOutlinedIcon from '@mui/icons-material/InsertDriveFileOutlined';
import ImageOutlinedIcon from '@mui/icons-material/ImageOutlined';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutlineOutlined';
import Markdown from './Markdown';
import ReplyMeta from './ReplyMeta';
import Composer, { ComposerSend } from './Composer';
import { BRAND } from '../theme';
import type { Message } from '../types/models';

function greeting(name: string) {
  const h = new Date().getHours();
  const part = h < 5 ? 'Up late' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
  return name ? `${part}, ${name}` : part;
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <Tooltip title={done ? 'Copied' : 'Copy'}>
      <IconButton size="small" aria-label="Copy reply" onClick={() => {
        navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500); });
      }}>
        {done ? <CheckIcon sx={{ fontSize: 16 }} /> : <ContentCopyIcon sx={{ fontSize: 16 }} />}
      </IconButton>
    </Tooltip>
  );
}

function UserBubble({ m }: { m: Message }) {
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 0.75 }}>
      {m.attachments && m.attachments.length > 0 && (
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, justifyContent: 'flex-end' }}>
          {m.attachments.map((a) => (
            <Chip key={a.id} size="small" label={a.name} variant="outlined"
              icon={a.kind === 'image' ? <ImageOutlinedIcon /> : <InsertDriveFileOutlinedIcon />} />
          ))}
        </Box>
      )}
      {m.content && (
        <Box sx={{
          bgcolor: BRAND.blue, color: '#fff', px: 2, py: 1.25, borderRadius: '18px 18px 4px 18px',
          maxWidth: { xs: '88%', md: '75%' }, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', fontSize: 15.5,
        }}>
          {m.content}
        </Box>
      )}
    </Box>
  );
}

function AssistantBubble({ m, streaming, status }: { m: Message, streaming?: boolean, status?: string }) {
  return (
    <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'flex-start' }}>
      <Box sx={{
        width: 30, height: 30, borderRadius: '9px', bgcolor: BRAND.blue, color: '#fff', flexShrink: 0, mt: 0.25,
        display: { xs: 'none', sm: 'grid' }, placeItems: 'center',
      }}>
        <AutoAwesomeIcon sx={{ fontSize: 17 }} />
      </Box>
      <Box sx={{ minWidth: 0, flex: 1 }}>
        <Box sx={{
          bgcolor: m.failed ? '#fdecea' : BRAND.assistantBubble, color: '#0b1220', px: 2, py: 1.25,
          borderRadius: '4px 18px 18px 18px', display: 'inline-block', maxWidth: '100%', fontSize: 15.5,
          overflowWrap: 'anywhere', '& .md code': { bgcolor: 'rgba(255,255,255,0.55)' },
        }}>
          {m.failed && <ErrorOutlineIcon sx={{ fontSize: 18, color: 'error.main', mr: 0.75, verticalAlign: '-3px' }} />}
          {m.content ? <Markdown text={m.content} /> : null}
          {streaming && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: m.content ? 1 : 0, color: '#334155' }}>
              <span className="typing"><span /><span /><span /></span>
              {status && <Typography sx={{ fontSize: 13.5, fontStyle: 'italic' }}>{status}</Typography>}
            </Box>
          )}
          {m.images?.map((src, i) => (
            <Box key={i} component="img" src={src} alt={`Screenshot ${i + 1}`}
              sx={{ display: 'block', maxWidth: '100%', borderRadius: 2, mt: 1, border: `1px solid ${BRAND.border}` }} />
          ))}
          {!streaming && <ReplyMeta sources={m.sources} usage={m.usage} files={m.files} />}
        </Box>
        {!streaming && m.content && !m.failed && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.25, color: 'text.secondary' }}>
            <CopyButton text={m.content} />
            {m.model && <Typography sx={{ fontSize: 12 }}>{m.model}</Typography>}
          </Box>
        )}
      </Box>
    </Box>
  );
}

export interface ChatViewProps {
  messages: Message[]
  loading: boolean
  streaming: boolean
  status: string
  ownerName: string
  heading?: ReactNode
  emptyTitle?: string
  emptyBelow?: ReactNode
  disabledTools: string[]
  onToolsChange: (tools: string[]) => void
  onSend: (msg: ComposerSend) => void
  onStop: () => void
  composerKey: string
}

export default function ChatView(props: ChatViewProps) {
  const { messages, streaming, status } = props;
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  useEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages, status]);

  // When the chat area shrinks (keyboard opens, composer grows), stay pinned to the latest message.
  useEffect(() => {
    const el = scroller.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => { if (stick.current) el.scrollTop = el.scrollHeight; });
    ro.observe(el);
    return () => ro.disconnect();
  }, [props.loading, messages.length === 0]);

  const empty = messages.length === 0 && !props.loading;
  // On phones, focusing on load pops the keyboard and jumps the page, so only desktop autofocuses.
  const touch = typeof window !== 'undefined' && window.matchMedia?.('(pointer: coarse)').matches;
  const composer = (
    <Composer key={props.composerKey} onSend={props.onSend} busy={streaming} onStop={props.onStop}
      placeholder={empty ? 'Ask Jarvis...' : 'Reply to Jarvis...'}
      autoFocus={!touch} disabledTools={props.disabledTools} onToolsChange={props.onToolsChange} />
  );

  if (empty) {
    return (
      <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden', overscrollBehavior: 'contain',
        display: 'flex', flexDirection: 'column', alignItems: 'center', px: 2, pt: { xs: 6, md: props.emptyBelow ? '12vh' : '22vh' }, pb: 4 }}>
        <Box sx={{ width: '100%', maxWidth: 620 }}>
          {props.heading}
          {props.emptyTitle && (
            <Typography sx={{ textAlign: 'center', color: BRAND.blueDark, fontWeight: 600, mb: 0.5, fontSize: 15 }}>
              {props.emptyTitle}
            </Typography>
          )}
          <Typography component="h1" title={greeting(props.ownerName)} sx={{ textAlign: 'center', fontWeight: 500,
            color: '#1e293b', mb: 2.5, fontSize: { xs: 22, md: 24 }, letterSpacing: '-0.01em' }}>
            How can I help you today{props.ownerName ? `, ${props.ownerName}` : ''}?
          </Typography>
          {composer}
          {props.emptyBelow}
        </Box>
      </Box>
    );
  }

  return (
    <>
      <Box ref={scroller} onScroll={(e) => {
        const el = e.currentTarget;
        stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      }} sx={{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden', overscrollBehavior: 'contain',
        WebkitOverflowScrolling: 'touch', px: { xs: 1.5, md: 3 } }}>
        <Box sx={{ maxWidth: 820, mx: 'auto', py: 3, display: 'flex', flexDirection: 'column', gap: 2.5 }}>
          {props.loading && <Typography sx={{ color: 'text.secondary', textAlign: 'center' }}>Loading chat...</Typography>}
          {messages.map((m, i) => {
            const last = i === messages.length - 1;
            return m.role === 'user'
              ? <UserBubble key={i} m={m} />
              : <AssistantBubble key={i} m={m} streaming={last && streaming} status={last ? status : ''} />;
          })}
        </Box>
      </Box>
      <Box sx={{ flexShrink: 0, px: { xs: 1.5, md: 3 }, pb: 'calc(env(safe-area-inset-bottom) + 14px)', pt: 1,
        pl: { xs: 'max(12px, env(safe-area-inset-left))' }, pr: { xs: 'max(12px, env(safe-area-inset-right))' } }}>
        <Box sx={{ maxWidth: 820, mx: 'auto' }}>
          {composer}
          <Typography sx={{ textAlign: 'center', fontSize: 11.5, color: 'text.secondary', mt: 0.75 }}>
            Jarvis can make mistakes. Check important details with the sources listed under each reply.
          </Typography>
        </Box>
      </Box>
    </>
  );
}
