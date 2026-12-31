import { useEffect, useRef, useState, ClipboardEvent, DragEvent, KeyboardEvent } from 'react';
import Box from '@mui/material/Box';
import IconButton from '@mui/material/IconButton';
import InputBase from '@mui/material/InputBase';
import Tooltip from '@mui/material/Tooltip';
import Chip from '@mui/material/Chip';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import ListItemIcon from '@mui/material/ListItemIcon';
import ListItemText from '@mui/material/ListItemText';
import Switch from '@mui/material/Switch';
import Typography from '@mui/material/Typography';
import CircularProgress from '@mui/material/CircularProgress';
import AddIcon from '@mui/icons-material/Add';
import TuneIcon from '@mui/icons-material/Tune';
import MicNoneIcon from '@mui/icons-material/MicNone';
import MicIcon from '@mui/icons-material/Mic';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import StopIcon from '@mui/icons-material/Stop';
import LanguageIcon from '@mui/icons-material/Language';
import TravelExploreIcon from '@mui/icons-material/TravelExplore';
import InsertDriveFileOutlinedIcon from '@mui/icons-material/InsertDriveFileOutlined';
import ImageOutlinedIcon from '@mui/icons-material/ImageOutlined';
import { BRAND } from '../theme';
import { errorText, uploadFile } from '../api';
import type { Attachment } from '../types/models';

export interface ComposerSend {
  text: string
  attachments: Attachment[]
  disabledTools: string[]
}

interface PendingFile {
  key: string
  name: string
  status: 'uploading' | 'ready' | 'error'
  attachment?: Attachment
  error?: string
}

const TOOL_GROUPS = [
  { id: 'web', label: 'Web search & reading', hint: 'Find and read pages and PDFs', icon: <LanguageIcon /> },
  { id: 'browser', label: 'Browser', hint: 'Open sites, click and type', icon: <TravelExploreIcon /> },
];

const SpeechRecognitionImpl: any = typeof window !== 'undefined'
  ? (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition : undefined;

export default function Composer({ onSend, busy, onStop, placeholder, autoFocus, disabledTools, onToolsChange }: {
  onSend: (msg: ComposerSend) => void
  busy: boolean
  onStop: () => void
  placeholder: string
  autoFocus?: boolean
  disabledTools: string[]
  onToolsChange: (tools: string[]) => void
}) {
  const [text, setText] = useState('');
  const [files, setFiles] = useState<PendingFile[]>([]);
  const [toolsAnchor, setToolsAnchor] = useState<HTMLElement | null>(null);
  const [listening, setListening] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const recognition = useRef<any>(null);
  const baseText = useRef('');

  useEffect(() => { if (autoFocus) inputRef.current?.focus(); }, [autoFocus]);
  useEffect(() => () => recognition.current?.stop(), []);

  const uploading = files.some((f) => f.status === 'uploading');
  const ready = files.filter((f) => f.status === 'ready' && f.attachment).map((f) => f.attachment!);
  const canSend = !busy && !uploading && (text.trim().length > 0 || ready.length > 0);

  const addFiles = (list: FileList | File[]) => {
    Array.from(list).slice(0, 10).forEach((file) => {
      const key = `${file.name}-${Date.now()}-${Math.random()}`;
      setFiles((prev) => [...prev, { key, name: file.name, status: 'uploading' }]);
      uploadFile(file)
        .then((attachment) => setFiles((prev) => prev.map((f) => (f.key === key
          ? { ...f, status: 'ready', attachment } : f))))
        .catch((err) => setFiles((prev) => prev.map((f) => (f.key === key
          ? { ...f, status: 'error', error: errorText(err, 'Upload failed') } : f))));
    });
  };

  const send = () => {
    if (!canSend) return;
    recognition.current?.stop();
    onSend({ text: text.trim(), attachments: ready, disabledTools });
    setText('');
    setFiles([]);
  };

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !(e.nativeEvent as any).isComposing) {
      e.preventDefault();
      send();
    }
  };

  const toggleMic = () => {
    if (!SpeechRecognitionImpl) return;
    if (listening) { recognition.current?.stop(); return; }
    const rec = new SpeechRecognitionImpl();
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = navigator.language || 'en-US';
    baseText.current = text ? `${text.trimEnd()} ` : '';
    rec.onresult = (event: any) => {
      let said = '';
      for (let i = 0; i < event.results.length; i++) said += event.results[i][0].transcript;
      setText(baseText.current + said);
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recognition.current = rec;
    rec.start();
    setListening(true);
  };

  const onPaste = (e: ClipboardEvent) => {
    const pasted = Array.from(e.clipboardData.files || []);
    if (pasted.length) { e.preventDefault(); addFiles(pasted); }
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files);
  };

  const toolsOff = disabledTools.length > 0;

  return (
    <Box
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      sx={{
        width: '100%', minWidth: 0, maxWidth: '100%', bgcolor: '#fff', borderRadius: '18px', px: 1.25, pt: 1.25, pb: 1,
        border: `1px solid ${dragging ? BRAND.blue : '#e6ebf1'}`,
        boxShadow: '0 4px 18px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04)',
        transition: 'border-color .15s, box-shadow .15s',
        '&:focus-within': { borderColor: '#90caf9', boxShadow: '0 6px 28px rgba(25, 118, 210, 0.12)' },
      }}>
      {files.length > 0 && (
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, px: 0.5, pb: 1 }}>
          {files.map((f) => (
            <Tooltip key={f.key} title={f.error || (f.attachment?.documentId ? 'Indexed: Jarvis can search it in any chat for 90 days'
              : f.attachment?.indexError || '')}>
              <Chip size="small" label={f.name}
                color={f.status === 'error' ? 'error' : 'default'}
                variant={f.status === 'error' ? 'outlined' : 'filled'}
                icon={f.status === 'uploading' ? <CircularProgress size={14} />
                  : f.attachment?.kind === 'image' ? <ImageOutlinedIcon /> : <InsertDriveFileOutlinedIcon />}
                onDelete={() => setFiles((prev) => prev.filter((x) => x.key !== f.key))}
                sx={{ maxWidth: 240, bgcolor: f.status === 'error' ? undefined : 'rgba(25,118,210,0.08)' }} />
            </Tooltip>
          ))}
        </Box>
      )}
      <InputBase
        inputRef={inputRef}
        multiline maxRows={10} fullWidth
        placeholder={listening ? 'Listening...' : placeholder}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        inputProps={{ 'aria-label': 'Message' }}
        sx={{ px: 0.75, fontSize: 15, lineHeight: 1.5, minHeight: 44, alignItems: 'flex-start' }}
      />
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.75 }}>
        <Tooltip title="Attach files (text, code, PDF, images)">
          <IconButton size="small" onClick={() => fileInput.current?.click()} aria-label="Attach files"
            sx={{ bgcolor: BRAND.softButton, width: 30, height: 30, color: '#475569', '&:hover': { bgcolor: '#e2e8f0' } }}>
            <AddIcon fontSize="small" />
          </IconButton>
        </Tooltip>
        <input ref={fileInput} type="file" multiple hidden
          accept=".txt,.md,.csv,.json,.yaml,.yml,.xml,.html,.log,.py,.js,.ts,.tsx,.jsx,.java,.go,.rs,.rb,.php,.c,.cpp,.cs,.sql,.sh,.css,.pdf,image/png,image/jpeg,image/gif,image/webp"
          onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ''; }} />
        <Tooltip title="Tools">
          <IconButton size="small" onClick={(e) => setToolsAnchor(e.currentTarget)} aria-label="Tools"
            sx={{ bgcolor: toolsOff ? '#fef3c7' : BRAND.softButton, width: 30, height: 30,
              color: toolsOff ? '#b45309' : '#475569', '&:hover': { bgcolor: '#e2e8f0' } }}>
            <TuneIcon fontSize="small" />
          </IconButton>
        </Tooltip>
        {toolsOff && (
          <Typography sx={{ fontSize: 12, color: '#b45309', ml: 0.5 }}>
            {disabledTools.length === 2 ? 'Web and browser off' : disabledTools[0] === 'web' ? 'Web off' : 'Browser off'}
          </Typography>
        )}
        <Box sx={{ flex: 1 }} />
        <Tooltip title={SpeechRecognitionImpl ? (listening ? 'Stop dictation' : 'Dictate')
          : 'Voice input isn\'t available in this browser'}>
          <span>
            <IconButton size="small" onClick={toggleMic} disabled={!SpeechRecognitionImpl}
              aria-label={listening ? 'Stop dictation' : 'Dictate'}
              sx={{ color: listening ? 'error.main' : '#475569' }}>
              {listening ? <MicIcon /> : <MicNoneIcon />}
            </IconButton>
          </span>
        </Tooltip>
        {busy ? (
          <Tooltip title="Stop">
            <IconButton onClick={onStop} aria-label="Stop" sx={{
              bgcolor: '#0f172a', color: '#fff', width: 32, height: 32, '&:hover': { bgcolor: '#1e293b' },
            }}>
              <StopIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        ) : (
          <Tooltip title="Send (Enter)">
            <span>
              <IconButton onClick={send} disabled={!canSend} aria-label="Send" sx={{
                bgcolor: BRAND.blue, color: '#fff', width: 32, height: 32,
                '&:hover': { bgcolor: BRAND.blueDark },
                '&.Mui-disabled': { bgcolor: '#90caf9', color: '#fff' },
              }}>
                <ArrowUpwardIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
        )}
      </Box>

      <Menu anchorEl={toolsAnchor} open={!!toolsAnchor} onClose={() => setToolsAnchor(null)}
        slotProps={{ paper: { sx: { borderRadius: 2, minWidth: 280 } } }}>
        <Typography sx={{ px: 2, pt: 0.5, pb: 1, fontSize: 12, color: 'text.secondary' }}>
          Tools Jarvis may use in this chat
        </Typography>
        {TOOL_GROUPS.map((g) => {
          const on = !disabledTools.includes(g.id);
          return (
            <MenuItem key={g.id} onClick={() => onToolsChange(on ? [...disabledTools, g.id]
              : disabledTools.filter((t) => t !== g.id))}>
              <ListItemIcon>{g.icon}</ListItemIcon>
              <ListItemText primary={g.label} secondary={g.hint} />
              <Switch edge="end" size="small" checked={on} tabIndex={-1} />
            </MenuItem>
          );
        })}
      </Menu>
    </Box>
  );
}
