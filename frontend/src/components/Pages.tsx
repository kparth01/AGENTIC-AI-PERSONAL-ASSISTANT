import { useEffect, useState, ReactNode } from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import TextField from '@mui/material/TextField';
import Button from '@mui/material/Button';
import MenuItem from '@mui/material/MenuItem';
import Alert from '@mui/material/Alert';
import IconButton from '@mui/material/IconButton';
import Tooltip from '@mui/material/Tooltip';
import Chip from '@mui/material/Chip';
import Rating from '@mui/material/Rating';
import Switch from '@mui/material/Switch';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutlined';
import api, { clearAccessKey, errorText, getAccessKey } from '../api';
import { BRAND } from '../theme';
import type { AppSettings, IndexedDocument, Memory, ModelInfo, ScheduledTask } from '../types/models';

function Page({ title, subtitle, children }: { title: string, subtitle: string, children: ReactNode }) {
  return (
    <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden', overscrollBehavior: 'contain', px: { xs: 2, md: 4 }, py: { xs: 3, md: 5 } }}>
      <Box sx={{ maxWidth: 760, mx: 'auto' }}>
        <Typography component="h1" sx={{ fontSize: 28, fontWeight: 600, color: '#0f172a', letterSpacing: '-0.01em' }}>
          {title}
        </Typography>
        <Typography sx={{ color: 'text.secondary', mb: 3 }}>{subtitle}</Typography>
        {children}
      </Box>
    </Box>
  );
}

function Card({ title, children }: { title: string, children: ReactNode }) {
  return (
    <Box sx={{ border: `1px solid ${BRAND.border}`, borderRadius: 3, p: { xs: 2, md: 3 }, mb: 2.5, bgcolor: '#fff',
      boxShadow: '0 1px 3px rgba(15,23,42,0.04)' }}>
      <Typography sx={{ fontWeight: 600, mb: 2 }}>{title}</Typography>
      {children}
    </Box>
  );
}

export function SettingsPage({ models, settings, status, onSaved, onLock }: {
  models: ModelInfo[], settings: AppSettings | null, status: any, onSaved: (s: AppSettings) => void,
  onLock: () => void,
}) {
  const [form, setForm] = useState<AppSettings>({ owner_name: '', custom_instructions: '', default_model: '' });
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean, text: string } | null>(null);
  useEffect(() => { if (settings) setForm(settings); }, [settings]);

  const save = () => {
    setSaving(true);
    setMessage(null);
    api.put('/settings', form)
      .then((r) => { onSaved(r.data); setMessage({ ok: true, text: 'Saved.' }); })
      .catch((err) => setMessage({ ok: false, text: errorText(err) }))
      .finally(() => setSaving(false));
  };

  return (
    <Page title="Settings" subtitle="How Jarvis knows you and which model answers by default.">
      <Card title="Personalisation">
        <TextField fullWidth label="Your name" value={form.owner_name} sx={{ mb: 2 }}
          onChange={(e) => setForm({ ...form, owner_name: e.target.value })} />
        <TextField fullWidth multiline minRows={4} maxRows={14} label="Custom instructions"
          value={form.custom_instructions}
          onChange={(e) => setForm({ ...form, custom_instructions: e.target.value })}
          placeholder="Anything Jarvis should always keep in mind: how you like answers, your role, preferences."
          helperText="Applies to every chat on the web and Telegram." />
      </Card>
      <Card title="Model">
        <TextField select fullWidth label="Default model" value={form.default_model || ''}
          onChange={(e) => setForm({ ...form, default_model: e.target.value })}
          helperText="New chats start with this model. You can switch per chat from the top bar.">
          {models.map((m) => (
            <MenuItem key={m.id} value={m.id}>
              {m.id}
              <Typography component="span" sx={{ ml: 1, fontSize: 12, color: 'text.secondary' }}>
                {Math.round(m.contextWindow / 1000)}k context{m.vision ? ' · images' : ''}
              </Typography>
            </MenuItem>
          ))}
        </TextField>
      </Card>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, mb: 3 }}>
        <Button variant="contained" onClick={save} disabled={saving || !settings}>
          {saving ? 'Saving...' : 'Save changes'}
        </Button>
        {message && <Typography sx={{ color: message.ok ? 'success.main' : 'error.main', fontSize: 14 }}>
          {message.text}</Typography>}
      </Box>
      <Card title="Connection">
        {status ? (
          <Box sx={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', columnGap: 3, rowGap: 1, fontSize: 14 }}>
            <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Provider</Typography>
            <Typography sx={{ fontSize: 14 }}>{status.provider}</Typography>
            <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Housekeeping model</Typography>
            <Typography sx={{ fontSize: 14 }}>{status.small_model}</Typography>
            <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Telegram</Typography>
            <Typography sx={{ fontSize: 14 }}>{status.telegram}</Typography>
            <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Tools</Typography>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
              {(status.tools || []).map((t: string) => <Chip key={t} label={t} size="small" />)}
            </Box>
          </Box>
        ) : <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Loading...</Typography>}
        {getAccessKey() && (
          <Button sx={{ mt: 2 }} color="inherit" variant="outlined" onClick={() => { clearAccessKey(); onLock(); }}>
            Forget the access key on this browser
          </Button>
        )}
      </Card>
    </Page>
  );
}

export function MemoryPage() {
  const [memories, setMemories] = useState<Memory[] | null>(null);
  const [text, setText] = useState('');
  const [importance, setImportance] = useState<number | null>(3);
  const [error, setError] = useState('');

  const load = () => api.get('/memories').then((r) => setMemories(r.data.memories))
    .catch((err) => setError(errorText(err)));
  useEffect(() => { load(); }, []);

  const add = () => {
    if (!text.trim()) return;
    api.post('/memories', { content: text.trim(), category: 'fact', importance: importance || 3 })
      .then(() => { setText(''); load(); })
      .catch((err) => setError(errorText(err)));
  };

  return (
    <Page title="Memory" subtitle="Permanent memories Jarvis keeps across every chat on the web and Telegram.">
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}
      <Card title="Add a memory">
        <TextField fullWidth multiline maxRows={4} value={text} onChange={(e) => setText(e.target.value)}
          placeholder="e.g. I prefer window seats. My gym is at Tanjong Pagar."
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); add(); } }} />
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mt: 1.5 }}>
          <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Importance</Typography>
          <Rating value={importance} onChange={(_, v) => setImportance(v)} size="small" />
          <Typography sx={{ flex: 1, fontSize: 12, color: 'text.secondary' }}>4+ is always in context</Typography>
          <Button variant="contained" onClick={add} disabled={!text.trim()}>Remember</Button>
        </Box>
      </Card>
      <Card title={memories ? `${memories.length} memor${memories.length === 1 ? 'y' : 'ies'}` : 'Memories'}>
        {memories === null && <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Loading...</Typography>}
        {memories?.length === 0 && (
          <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
            Nothing yet. Tell Jarvis about yourself in a chat, or add something above.
          </Typography>
        )}
        {memories?.map((m) => (
          <Box key={m.id} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5, py: 1.25,
            borderTop: `1px solid ${BRAND.border}`, '&:first-of-type': { borderTop: 'none', pt: 0 } }}>
            <Box sx={{ flex: 1 }}>
              <Typography sx={{ fontSize: 15 }}>{m.content}</Typography>
              <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', mt: 0.25 }}>
                <Chip label={m.category} size="small" variant="outlined" sx={{ height: 20, fontSize: 11 }} />
                <Rating value={m.importance} readOnly size="small" sx={{ fontSize: 14 }} />
              </Box>
            </Box>
            <Tooltip title="Forget">
              <IconButton size="small" aria-label={`Forget: ${m.content}`}
                onClick={() => api.delete(`/memories/${m.id}`).then(load).catch((err) => setError(errorText(err)))}>
                <DeleteOutlineIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
        ))}
      </Card>
    </Page>
  );
}

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '');

export function DocumentsPage() {
  const [docs, setDocs] = useState<IndexedDocument[] | null>(null);
  const [days, setDays] = useState(90);
  const [error, setError] = useState('');

  const load = () => api.get('/documents').then((r) => { setDocs(r.data.documents); setDays(r.data.retentionDays); })
    .catch((err) => setError(errorText(err)));
  useEffect(() => { load(); }, []);

  return (
    <Page title="Documents"
      subtitle={`Files you attach in a chat are indexed so Jarvis can answer from them in any chat. Each is deleted automatically ${days} days after it was added.`}>
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}
      <Card title={docs ? `${docs.length} document${docs.length === 1 ? '' : 's'}` : 'Documents'}>
        {docs === null && <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Loading...</Typography>}
        {docs?.length === 0 && (
          <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
            Nothing indexed yet. Attach a PDF, text or code file in a chat with the + button.
          </Typography>
        )}
        {docs?.map((d) => (
          <Box key={d.documentId} sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 1.25,
            borderTop: `1px solid ${BRAND.border}`, '&:first-of-type': { borderTop: 'none', pt: 0 } }}>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography sx={{ fontSize: 15, wordBreak: 'break-all' }}>{d.name}</Typography>
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                {d.chunks} passage{d.chunks === 1 ? '' : 's'} · added {day(d.createdAt)} · deleted on {day(d.expiresAt)}
              </Typography>
            </Box>
            <Tooltip title="Delete now">
              <IconButton size="small" aria-label={`Delete ${d.name}`}
                onClick={() => api.delete(`/documents/${d.documentId}`).then(load).catch((err) => setError(errorText(err)))}>
                <DeleteOutlineIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
        ))}
      </Card>
    </Page>
  );
}

const at = (iso: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '');

export function SchedulesPage({ onOpenChat }: { onOpenChat: (id: string) => void }) {
  const [items, setItems] = useState<ScheduledTask[] | null>(null);
  const [tz, setTz] = useState('');
  const [telegram, setTelegram] = useState(true);
  const [error, setError] = useState('');

  const load = () => api.get('/schedules').then((r) => { setItems(r.data.schedules); setTz(r.data.timezone); setTelegram(r.data.telegramTarget); })
    .catch((err) => setError(errorText(err)));
  useEffect(() => { load(); }, []);
  const fail = (err: any) => setError(errorText(err));

  return (
    <Page title="Scheduled tasks"
      subtitle={`Ask in any chat, e.g. "every weekday at 9 send me AI news". Times are ${tz || 'local'}; results go to your Telegram and to the task's own chat.`}>
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}
      {!telegram && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          Telegram delivery isn't set up: set TELEGRAM_ALLOWED_USER_IDS on the API service. Results are still saved in each task's chat.
        </Alert>
      )}
      <Card title={items ? `${items.length} task${items.length === 1 ? '' : 's'}` : 'Tasks'}>
        {items === null && <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>Loading...</Typography>}
        {items?.length === 0 && (
          <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>No scheduled tasks yet.</Typography>
        )}
        {items?.map((s) => (
          <Box key={s.scheduleId} sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 1.25,
            borderTop: `1px solid ${BRAND.border}`, '&:first-of-type': { borderTop: 'none', pt: 0 } }}>
            <Box sx={{ flex: 1, minWidth: 0, cursor: 'pointer' }} onClick={() => onOpenChat(s.sessionId)}>
              <Typography sx={{ fontSize: 15 }}>{s.title}</Typography>
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                {s.when}{s.deliverTo ? ` · to ${s.deliverTo}` : ''}
                {s.enabled ? ` · next ${s.nextRunLocal || at(s.nextRunAt)}` : s.once && s.lastRunAt ? ' · done' : ' · paused'}
                {s.lastStatus ? ` · last: ${s.lastStatus}` : ''}
              </Typography>
            </Box>
            <Tooltip title={s.enabled ? 'Pause' : 'Resume'}>
              <Switch size="small" checked={s.enabled} slotProps={{ input: { 'aria-label': `${s.enabled ? 'Pause' : 'Resume'} ${s.title}` } }}
                onChange={(e) => api.patch(`/schedules/${s.scheduleId}`, { enabled: e.target.checked }).then(load).catch(fail)} />
            </Tooltip>
            <Tooltip title="Delete">
              <IconButton size="small" aria-label={`Delete ${s.title}`}
                onClick={() => api.delete(`/schedules/${s.scheduleId}`).then(load).catch(fail)}>
                <DeleteOutlineIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
        ))}
      </Card>
    </Page>
  );
}
