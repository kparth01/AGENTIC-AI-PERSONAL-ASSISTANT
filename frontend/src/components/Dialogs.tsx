import { useEffect, useRef, useState } from 'react';
import Dialog from '@mui/material/Dialog';
import DialogTitle from '@mui/material/DialogTitle';
import DialogContent from '@mui/material/DialogContent';
import DialogActions from '@mui/material/DialogActions';
import DialogContentText from '@mui/material/DialogContentText';
import TextField from '@mui/material/TextField';
import Button from '@mui/material/Button';
import Box from '@mui/material/Box';
import InputBase from '@mui/material/InputBase';
import Typography from '@mui/material/Typography';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import ListItemIcon from '@mui/material/ListItemIcon';
import Divider from '@mui/material/Divider';
import SearchIcon from '@mui/icons-material/Search';
import ChatBubbleOutlineIcon from '@mui/icons-material/ChatBubbleOutlineOutlined';
import FolderOutlinedIcon from '@mui/icons-material/FolderOutlined';
import OutboxOutlinedIcon from '@mui/icons-material/OutboxOutlined';
import CheckIcon from '@mui/icons-material/Check';
import api from '../api';
import { BRAND } from '../theme';
import type { ChatSummary, Project } from '../types/models';

function when(iso: string | null) {
  if (!iso) return '';
  const d = new Date(iso);
  const days = Math.floor((Date.now() - d.getTime()) / 86_400_000);
  if (days < 1) return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (days < 7) return d.toLocaleDateString([], { weekday: 'short' });
  return d.toLocaleDateString([], { day: 'numeric', month: 'short' });
}

export function SearchDialog({ open, onClose, onPick, recent, projects }: {
  open: boolean, onClose: () => void, onPick: (id: string) => void, recent: ChatSummary[], projects: Project[],
}) {
  const [q, setQ] = useState('');
  const [results, setResults] = useState<ChatSummary[] | null>(null);
  const [active, setActive] = useState(0);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => { if (open) { setQ(''); setResults(null); setActive(0); } }, [open]);
  useEffect(() => {
    window.clearTimeout(timer.current);
    if (!q.trim()) { setResults(null); return; }
    timer.current = window.setTimeout(() => {
      api.get('/chats/search', { params: { q } }).then((r) => { setResults(r.data.results); setActive(0); })
        .catch(() => setResults([]));
    }, 200);
    return () => window.clearTimeout(timer.current);
  }, [q]);

  const list = results ?? recent.slice(0, 8);
  const projectName = (id: string | null) => projects.find((p) => p.projectId === id)?.name;
  const pick = (id: string) => { onPick(id); onClose(); };

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm"
      slotProps={{ paper: { sx: { position: 'fixed', top: { xs: 16, md: '12vh' }, m: 1 } } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 2, py: 1.5, borderBottom: `1px solid ${BRAND.border}` }}>
        <SearchIcon sx={{ color: 'text.secondary' }} />
        <InputBase autoFocus fullWidth placeholder="Search chats and messages" value={q}
          inputProps={{ 'aria-label': 'Search chats' }}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => Math.min(a + 1, list.length - 1)); }
            if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
            if (e.key === 'Enter' && list[active]) pick(list[active].sessionId);
          }} />
      </Box>
      <Box sx={{ maxHeight: '55vh', overflowY: 'auto', py: 1 }}>
        <Typography sx={{ px: 2, py: 0.5, fontSize: 12, fontWeight: 600, color: 'text.secondary' }}>
          {results ? `${results.length} result${results.length === 1 ? '' : 's'}` : 'Recent'}
        </Typography>
        {list.length === 0 && (
          <Typography sx={{ px: 2, py: 2, color: 'text.secondary', fontSize: 14 }}>
            {results ? 'No chats match.' : 'No chats yet.'}
          </Typography>
        )}
        {list.map((c, i) => (
          <Box key={c.sessionId} onClick={() => pick(c.sessionId)} onMouseEnter={() => setActive(i)}
            sx={{ display: 'flex', gap: 1.5, px: 2, py: 1, cursor: 'pointer',
              bgcolor: i === active ? BRAND.sidebarHover : 'transparent' }}>
            <ChatBubbleOutlineIcon sx={{ fontSize: 18, mt: 0.3, color: BRAND.blueDark }} />
            <Box sx={{ minWidth: 0, flex: 1 }}>
              <Box sx={{ display: 'flex', gap: 1, alignItems: 'baseline' }}>
                <Typography noWrap sx={{ fontSize: 14.5, fontWeight: 500, flex: 1 }}>{c.topic || 'New chat'}</Typography>
                <Typography sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>{when(c.updatedAt)}</Typography>
              </Box>
              {(c.snippet || projectName(c.projectId)) && (
                <Typography noWrap sx={{ fontSize: 13, color: 'text.secondary' }}>
                  {projectName(c.projectId) ? `${projectName(c.projectId)} · ` : ''}{c.snippet}
                </Typography>
              )}
            </Box>
          </Box>
        ))}
      </Box>
    </Dialog>
  );
}

export function ProjectDialog({ open, project, onClose, onSave, onDelete }: {
  open: boolean, project?: Project | null, onClose: () => void,
  onSave: (name: string, instructions: string) => void, onDelete?: () => void,
}) {
  const [name, setName] = useState('');
  const [instructions, setInstructions] = useState('');
  useEffect(() => {
    if (open) { setName(project?.name || ''); setInstructions(project?.instructions || ''); }
  }, [open, project]);
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <form onSubmit={(e) => { e.preventDefault(); if (name.trim()) onSave(name.trim(), instructions); }}>
        <DialogTitle>{project ? 'Edit project' : 'New project'}</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2, fontSize: 14 }}>
            A project keeps related chats together. Its instructions apply to every chat inside it.
          </DialogContentText>
          <TextField autoFocus fullWidth label="Name" value={name} onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Japan trip, Job search, Home renovation" sx={{ mb: 2 }} />
          <TextField fullWidth multiline minRows={4} maxRows={12} label="Instructions (optional)"
            value={instructions} onChange={(e) => setInstructions(e.target.value)}
            placeholder="e.g. Show prices in SGD. Keep answers short. I'm travelling in April." />
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          {project && onDelete && <Button color="error" onClick={onDelete} sx={{ mr: 'auto' }}>Delete project</Button>}
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={!name.trim()}>{project ? 'Save' : 'Create project'}</Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

export function PromptDialog({ open, title, label, initial, confirm, onClose, onSubmit }: {
  open: boolean, title: string, label: string, initial: string, confirm: string,
  onClose: () => void, onSubmit: (value: string) => void,
}) {
  const [value, setValue] = useState(initial);
  useEffect(() => { if (open) setValue(initial); }, [open, initial]);
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="xs">
      <form onSubmit={(e) => { e.preventDefault(); if (value.trim()) onSubmit(value.trim()); }}>
        <DialogTitle>{title}</DialogTitle>
        <DialogContent>
          <TextField autoFocus fullWidth margin="dense" label={label} value={value}
            onChange={(e) => setValue(e.target.value)} />
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={!value.trim()}>{confirm}</Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

export function ConfirmDialog({ open, title, text, confirm, onClose, onConfirm }: {
  open: boolean, title: string, text: string, confirm: string, onClose: () => void, onConfirm: () => void,
}) {
  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{title}</DialogTitle>
      <DialogContent><DialogContentText>{text}</DialogContentText></DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        <Button onClick={onClose}>Cancel</Button>
        <Button color="error" variant="contained" onClick={onConfirm}>{confirm}</Button>
      </DialogActions>
    </Dialog>
  );
}

export function MoveMenu({ anchor, chat, projects, onClose, onMove }: {
  anchor: HTMLElement | null, chat: ChatSummary | null, projects: Project[], onClose: () => void,
  onMove: (projectId: string) => void,
}) {
  return (
    <Menu anchorEl={anchor} open={!!anchor && !!chat} onClose={onClose}
      slotProps={{ paper: { sx: { borderRadius: 2, minWidth: 220 } } }}>
      <Typography sx={{ px: 2, pt: 0.5, pb: 1, fontSize: 12, color: 'text.secondary' }}>Move to</Typography>
      {projects.length === 0 && <MenuItem disabled>No projects yet</MenuItem>}
      {projects.map((p) => (
        <MenuItem key={p.projectId} onClick={() => onMove(p.projectId)}>
          <ListItemIcon><FolderOutlinedIcon fontSize="small" /></ListItemIcon>
          <Box sx={{ flex: 1 }}>{p.name}</Box>
          {chat?.projectId === p.projectId && <CheckIcon fontSize="small" color="primary" />}
        </MenuItem>
      ))}
      {chat?.projectId && <Divider />}
      {chat?.projectId && (
        <MenuItem onClick={() => onMove('')}>
          <ListItemIcon><OutboxOutlinedIcon fontSize="small" /></ListItemIcon>Remove from project
        </MenuItem>
      )}
    </Menu>
  );
}

export { when };
