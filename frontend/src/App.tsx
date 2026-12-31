import { useCallback, useEffect, useRef, useState } from 'react';
import Box from '@mui/material/Box';
import Drawer from '@mui/material/Drawer';
import IconButton from '@mui/material/IconButton';
import Button from '@mui/material/Button';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import ListItemText from '@mui/material/ListItemText';
import Typography from '@mui/material/Typography';
import Snackbar from '@mui/material/Snackbar';
import Alert from '@mui/material/Alert';
import Tooltip from '@mui/material/Tooltip';
import useMediaQuery from '@mui/material/useMediaQuery';
import MenuIcon from '@mui/icons-material/Menu';
import KeyboardArrowDownIcon from '@mui/icons-material/KeyboardArrowDown';
import CheckIcon from '@mui/icons-material/Check';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import FolderOutlinedIcon from '@mui/icons-material/FolderOutlined';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import ChatBubbleOutlineIcon from '@mui/icons-material/ChatBubbleOutlineOutlined';
import MoreHorizIcon from '@mui/icons-material/MoreHoriz';
import { useTheme } from '@mui/material/styles';

import api, { errorText, setAccessKey, streamChat } from './api';
import Sidebar, { ChatMenu } from './components/Sidebar';
import ChatView from './components/ChatView';
import type { ComposerSend } from './components/Composer';
import { ConfirmDialog, MoveMenu, ProjectDialog, PromptDialog, SearchDialog, when } from './components/Dialogs';
import { DocumentsPage, MemoryPage, SchedulesPage, SettingsPage } from './components/Pages';
import AccessKeyDialog from './components/AccessKeyDialog';
import Logo from './components/layouts/Logo';
import { BRAND } from './theme';
import type { AppSettings, ChatSummary, Message, ModelInfo, Project } from './types/models';

type View = 'chat' | 'project' | 'memory' | 'documents' | 'schedules' | 'settings';
type Gate = 'checking' | 'key' | 'unconfigured' | 'open';

const COLLAPSE_KEY = 'assistant-sidebar-collapsed';

export default function App() {
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));

  const [gate, setGate] = useState<Gate>('checking');
  const [projects, setProjects] = useState<Project[]>([]);
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [defaultModel, setDefaultModel] = useState('');
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [status, setStatus] = useState<any>(null);

  const [view, setView] = useState<View>('chat');
  const [activeChatId, setActiveChatId] = useState<string | null>(null);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [loadingChat, setLoadingChat] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [workStatus, setWorkStatus] = useState('');
  const [chatModel, setChatModel] = useState('');
  const [disabledTools, setDisabledTools] = useState<string[]>([]);

  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSE_KEY) === '1');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [projectDialog, setProjectDialog] = useState<{ open: boolean, project: Project | null }>({ open: false, project: null });
  const [renaming, setRenaming] = useState<ChatSummary | null>(null);
  const [moving, setMoving] = useState<{ chat: ChatSummary, anchor: HTMLElement } | null>(null);
  const [deleting, setDeleting] = useState<ChatSummary | null>(null);
  const [deletingProject, setDeletingProject] = useState<Project | null>(null);
  const [modelAnchor, setModelAnchor] = useState<HTMLElement | null>(null);
  const [chatMenu, setChatMenu] = useState<{ anchor: HTMLElement, chat: ChatSummary } | null>(null);
  const [toast, setToast] = useState<{ text: string, severity: 'error' | 'success' | 'info' } | null>(null);

  // Which conversation the screen shows; a stream only paints while it still matches.
  const viewKey = useRef('draft-0');
  const abort = useRef<AbortController | null>(null);

  const fail = (err: any, fallback?: string) => setToast({ text: errorText(err, fallback), severity: 'error' });

  const refreshChats = useCallback(() => api.get('/chats').then((r) => setChats(r.data.chats)).catch(() => {}), []);
  const refreshProjects = useCallback(() => api.get('/projects').then((r) => setProjects(r.data.projects))
    .catch(() => {}), []);

  const loadAll = useCallback(() => {
    refreshChats();
    refreshProjects();
    api.get('/models').then((r) => {
      setModels(r.data.models);
      setDefaultModel(r.data.default);
      setChatModel((m) => m || r.data.default);
    }).catch(() => {});
    api.get('/settings').then((r) => setSettings(r.data)).catch(() => {});
    api.get('/status').then((r) => setStatus(r.data)).catch(() => {});
  }, [refreshChats, refreshProjects]);

  const checkAccess = useCallback(() => {
    api.get('/auth/check')
      .then(() => { setGate('open'); loadAll(); })
      .catch((err) => {
        const code = err?.response?.status;
        setGate(code === 503 ? 'unconfigured' : code === 401 ? 'key' : 'open');
        if (code !== 401 && code !== 503) fail(err, 'Can\'t reach the assistant API.');
      });
  }, [loadAll]);

  useEffect(() => { checkAccess(); }, [checkAccess]);
  useEffect(() => { localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0'); }, [collapsed]);

  // ---- navigation ------------------------------------------------------------------
  const closeDrawer = () => setDrawerOpen(false);

  const newChat = useCallback((projectId: string | null = null) => {
    viewKey.current = `draft-${Date.now()}`;
    setView(projectId ? 'project' : 'chat');
    setActiveChatId(null);
    setActiveProjectId(projectId);
    setMessages([]);
    setWorkStatus('');
    setStreaming(false);
    setChatModel(defaultModel);
    closeDrawer();
  }, [defaultModel]);

  const openChat = useCallback((id: string) => {
    viewKey.current = id;
    setView('chat');
    setActiveChatId(id);
    setMessages([]);
    setWorkStatus('');
    setStreaming(false);
    setLoadingChat(true);
    closeDrawer();
    api.get(`/chats/${id}`)
      .then((r) => {
        if (viewKey.current !== id) return;
        setMessages(r.data.messages);
        setActiveProjectId(r.data.projectId);
        setChatModel(r.data.model || defaultModel);
      })
      .catch((err) => fail(err, 'Couldn\'t open that chat.'))
      .finally(() => setLoadingChat(false));
  }, [defaultModel]);

  const showPage = (page: View) => {
    viewKey.current = `page-${page}`;
    setView(page);
    setActiveChatId(null);
    closeDrawer();
  };

  // Keyboard shortcuts the browser lets a page use.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (!mod || gate !== 'open') return;
      const key = e.key.toLowerCase();
      if (key === 'k' && !e.shiftKey) { e.preventDefault(); setSearchOpen(true); }
      else if (key === 'o' && e.shiftKey) { e.preventDefault(); newChat(); }
      else if (key === 'e' && e.shiftKey) { e.preventDefault(); setProjectDialog({ open: true, project: null }); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [gate, newChat]);

  // ---- sending -----------------------------------------------------------------------
  const send = async ({ text, attachments, disabledTools: off }: ComposerSend) => {
    let key = viewKey.current;
    const draft = !activeChatId;
    const paint = (fn: (msgs: Message[]) => Message[]) => { if (viewKey.current === key) setMessages(fn); };
    const patchLast = (patch: Partial<Message> | ((m: Message) => Partial<Message>)) => paint((msgs) => {
      const copy = msgs.slice();
      const last = copy[copy.length - 1];
      copy[copy.length - 1] = { ...last, ...(typeof patch === 'function' ? patch(last) : patch) };
      return copy;
    });

    setMessages((msgs) => [...msgs,
      { role: 'user', content: text, attachments: attachments.map((a) => ({ id: a.id, name: a.name, kind: a.kind })) },
      { role: 'assistant', content: '' }]);
    setStreaming(true);
    setWorkStatus('');
    if (view === 'project') setView('chat');
    const controller = new AbortController();
    abort.current = controller;

    try {
      await streamChat({
        content: text,
        sessionId: activeChatId,
        projectId: draft ? activeProjectId : undefined,
        model: chatModel || undefined,
        attachments: attachments.map((a) => a.id),
        disabledTools: off,
      }, (ev) => {
        if (ev.type === 'session') {
          if (viewKey.current === key) { viewKey.current = ev.sessionId; setActiveChatId(ev.sessionId); }
          key = ev.sessionId;
          if (draft) refreshChats();
        } else if (ev.type === 'status') {
          if (viewKey.current === key) setWorkStatus(ev.text);
        } else if (ev.type === 'text') {
          patchLast((m) => ({ content: m.content + ev.delta }));
        } else if (ev.type === 'reset') {
          patchLast({ content: '' });
        } else if (ev.type === 'done') {
          patchLast({ content: ev.reply, sources: ev.sources, files: ev.files, usage: ev.usage, images: ev.images,
            failed: ev.failed, model: ev.failed ? undefined : chatModel });
        }
      }, controller.signal);
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        patchLast((m) => ({ content: m.content ? `${m.content}\n\n*(stopped)*` : '*(stopped)*' }));
      } else if (err?.status === 401) {
        setGate('key');
      } else {
        patchLast({ content: err?.detail || 'I couldn\'t reach the server. Please try again.', failed: true });
      }
    } finally {
      if (viewKey.current === key) { setStreaming(false); setWorkStatus(''); }
      abort.current = null;
      refreshChats();
    }
  };

  // ---- chat and project actions ------------------------------------------------------
  const pickModel = (model: string) => {
    setModelAnchor(null);
    setChatModel(model);
    if (activeChatId) api.patch(`/chats/${activeChatId}`, { model }).catch((err) => fail(err));
  };

  const saveProject = (name: string, instructions: string) => {
    const editing = projectDialog.project;
    const req = editing ? api.patch(`/projects/${editing.projectId}`, { name, instructions })
      : api.post('/projects', { name, instructions });
    req.then((r) => {
      setProjectDialog({ open: false, project: null });
      refreshProjects();
      if (!editing) newChat(r.data.projectId);
    }).catch((err) => fail(err));
  };

  const removeProject = (p: Project) => {
    api.delete(`/projects/${p.projectId}`).then(() => {
      setDeletingProject(null);
      setProjectDialog({ open: false, project: null });
      refreshProjects();
      refreshChats();
      if (activeProjectId === p.projectId) newChat();
      setToast({ text: `Deleted "${p.name}". Its chats moved to your chat list.`, severity: 'info' });
    }).catch((err) => fail(err));
  };

  const chatActions = {
    onRename: (c: ChatSummary) => setRenaming(c),
    onMove: (c: ChatSummary, anchor: HTMLElement) => setMoving({ chat: c, anchor }),
    onDelete: (c: ChatSummary) => setDeleting(c),
  };

  const activeProject = projects.find((p) => p.projectId === activeProjectId) || null;
  const activeChat = chats.find((c) => c.sessionId === activeChatId) || null;
  const projectChats = activeProjectId ? chats.filter((c) => c.projectId === activeProjectId) : [];
  const ownerName = settings?.owner_name || status?.owner || '';

  // ---- gates -------------------------------------------------------------------------
  if (gate === 'unconfigured') {
    return (
      <Box sx={{ height: '100%', display: 'grid', placeItems: 'center', p: 3, bgcolor: BRAND.sidebar }}>
        <Box sx={{ maxWidth: 460, textAlign: 'center' }}>
          <Box sx={{ display: 'flex', justifyContent: 'center', mb: 2 }}><Logo /></Box>
          <Typography sx={{ fontSize: 20, fontWeight: 600, mb: 1 }}>Almost ready</Typography>
          <Typography color="text.secondary">
            The server needs an access key before it accepts requests. Set <code>APP_ACCESS_KEY</code> on the
            assistant-api service in Railway, then reload this page.
          </Typography>
          <Button sx={{ mt: 3 }} variant="contained" onClick={checkAccess}>Try again</Button>
        </Box>
      </Box>
    );
  }

  const sidebar = (mobile: boolean) => (
    <Sidebar
      collapsed={!mobile && collapsed}
      onToggle={mobile ? undefined : () => setCollapsed((c) => !c)}
      projects={projects} chats={chats} activeChatId={activeChatId} activeProjectId={activeProjectId} view={view}
      onNewChat={() => newChat()}
      onNewProject={() => { setProjectDialog({ open: true, project: null }); closeDrawer(); }}
      onSearch={() => { setSearchOpen(true); closeDrawer(); }}
      onMemory={() => showPage('memory')}
      onDocuments={() => showPage('documents')}
      onSchedules={() => showPage('schedules')}
      onSettings={() => showPage('settings')}
      onSelectChat={openChat}
      onSelectProject={(id) => newChat(id)}
      chatActions={chatActions}
    />
  );

  const modelPicker = (view === 'chat' || view === 'project') && models.length > 0 && (
    <>
      <Button onClick={(e) => setModelAnchor(e.currentTarget)} endIcon={<KeyboardArrowDownIcon />}
        aria-label="Choose model"
        sx={{ color: '#334155', fontWeight: 500, fontSize: 13, borderRadius: 999, px: 1.5, py: 0.4,
          border: '1px solid #e2e8f0', bgcolor: '#fff', boxShadow: '0 1px 2px rgba(15,23,42,0.04)',
          '& .MuiButton-endIcon': { ml: 0.25 }, '&:hover': { bgcolor: '#f8fafc' } }}>
        {chatModel || defaultModel}
      </Button>
      <Menu anchorEl={modelAnchor} open={!!modelAnchor} onClose={() => setModelAnchor(null)}
        slotProps={{ paper: { sx: { borderRadius: 2, minWidth: 260 } } }}>
        <Typography sx={{ px: 2, pt: 0.5, pb: 1, fontSize: 12, color: 'text.secondary' }}>
          Model for this chat
        </Typography>
        {models.map((m) => (
          <MenuItem key={m.id} onClick={() => pickModel(m.id)}>
            <ListItemText primary={m.id}
              secondary={`${Math.round(m.contextWindow / 1000)}k context${m.vision ? ' · reads images' : ''}${m.id === defaultModel ? ' · default' : ''}`} />
            {(chatModel || defaultModel) === m.id && <CheckIcon fontSize="small" color="primary" sx={{ ml: 2 }} />}
          </MenuItem>
        ))}
      </Menu>
    </>
  );

  const crumb = (view === 'chat' && (activeProject || activeChat)) ? (
    <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0, color: 'text.secondary', fontSize: 14 }}>
      {activeProject && (
        <Box component="button" onClick={() => newChat(activeProject.projectId)} sx={{ all: 'unset', cursor: 'pointer',
          display: 'flex', alignItems: 'center', gap: 0.5, '&:hover': { color: BRAND.blue } }}>
          <FolderOutlinedIcon sx={{ fontSize: 16 }} />
          <Typography noWrap sx={{ fontSize: 14, maxWidth: 160 }}>{activeProject.name}</Typography>
        </Box>
      )}
      {activeProject && activeChat && <ChevronRightIcon sx={{ fontSize: 18 }} />}
      {activeChat && <Typography noWrap sx={{ fontSize: 14, color: '#334155' }}>{activeChat.topic}</Typography>}
      {activeChat && (
        <IconButton size="small" aria-label="Chat options" onClick={(e) => setChatMenu({ anchor: e.currentTarget, chat: activeChat })}>
          <MoreHorizIcon sx={{ fontSize: 18 }} />
        </IconButton>
      )}
    </Box>
  ) : null;

  const projectHeading = view === 'project' && activeProject ? (
    <Box sx={{ display: 'flex', justifyContent: 'center', mb: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, py: 0.5, borderRadius: 999,
        bgcolor: BRAND.sidebar, color: BRAND.blueDark }}>
        <FolderOutlinedIcon sx={{ fontSize: 18 }} />
        <Typography sx={{ fontSize: 14, fontWeight: 600 }}>Project</Typography>
        <Tooltip title="Edit project">
          <IconButton size="small" aria-label="Edit project"
            onClick={() => setProjectDialog({ open: true, project: activeProject })}>
            <EditOutlinedIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </Tooltip>
      </Box>
    </Box>
  ) : undefined;

  const projectBelow = view === 'project' && activeProject ? (
    <Box sx={{ mt: 4 }}>
      {activeProject.instructions && (
        <Box sx={{ mb: 3, p: 2, borderRadius: 3, bgcolor: BRAND.sidebar, border: `1px solid ${BRAND.border}` }}>
          <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', mb: 0.5 }}>INSTRUCTIONS</Typography>
          <Typography sx={{ fontSize: 14, whiteSpace: 'pre-wrap', color: '#334155' }}>{activeProject.instructions}</Typography>
        </Box>
      )}
      <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', mb: 1 }}>
        CHATS IN THIS PROJECT
      </Typography>
      {projectChats.length === 0 && (
        <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
          No chats yet. Start one above, or move a chat here from its menu.
        </Typography>
      )}
      {projectChats.map((c) => (
        <Box key={c.sessionId} onClick={() => openChat(c.sessionId)} sx={{ display: 'flex', alignItems: 'center',
          gap: 1.5, px: 1.5, py: 1.25, borderRadius: 2, cursor: 'pointer', borderBottom: `1px solid ${BRAND.border}`,
          '&:hover': { bgcolor: BRAND.sidebarHover } }}>
          <ChatBubbleOutlineIcon sx={{ fontSize: 18, color: BRAND.blueDark }} />
          <Typography noWrap sx={{ flex: 1, fontSize: 14.5 }}>{c.topic || 'New chat'}</Typography>
          <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>{when(c.updatedAt)}</Typography>
          <IconButton size="small" aria-label={`Options for ${c.topic}`}
            onClick={(e) => { e.stopPropagation(); setChatMenu({ anchor: e.currentTarget, chat: c }); }}>
            <MoreHorizIcon sx={{ fontSize: 18 }} />
          </IconButton>
        </Box>
      ))}
    </Box>
  ) : undefined;

  return (
    <Box sx={{ height: '100%', width: '100%', overflow: 'hidden', display: 'flex', bgcolor: '#fff' }}>
      {isMobile ? (
        <Drawer open={drawerOpen} onClose={closeDrawer} slotProps={{ paper: { sx: { border: 'none' } } }}>
          {sidebar(true)}
        </Drawer>
      ) : sidebar(false)}

      <Box component="main" sx={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column', height: '100%' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: { xs: 1, md: 2.5 }, minHeight: 60,
          pt: 'env(safe-area-inset-top)' }}>
          {isMobile && (
            <IconButton onClick={() => setDrawerOpen(true)} aria-label="Open menu"><MenuIcon /></IconButton>
          )}
          {modelPicker}
          <Box sx={{ flex: 1 }} />
          {crumb}
          {isMobile && (
            <Tooltip title="New chat">
              <IconButton onClick={() => newChat()} aria-label="New chat"><EditOutlinedIcon /></IconButton>
            </Tooltip>
          )}
        </Box>

        {(view === 'chat' || view === 'project') && (
          <ChatView
            composerKey={view === 'project' ? `p-${activeProjectId}` : activeChatId || 'draft'}
            messages={messages} loading={loadingChat} streaming={streaming} status={workStatus}
            ownerName={ownerName}
            heading={projectHeading}
            emptyTitle={view === 'project' ? activeProject?.name : undefined}
            emptyBelow={projectBelow}
            disabledTools={disabledTools} onToolsChange={setDisabledTools}
            onSend={send} onStop={() => abort.current?.abort()}
          />
        )}
        {view === 'memory' && <MemoryPage />}
        {view === 'documents' && <DocumentsPage />}
        {view === 'schedules' && <SchedulesPage onOpenChat={openChat} />}
        {view === 'settings' && (
          <SettingsPage models={models} settings={settings} status={status}
            onSaved={(s) => { setSettings(s); setDefaultModel(s.default_model); setToast({ text: 'Settings saved', severity: 'success' }); }}
            onLock={() => setGate('key')} />
        )}
      </Box>

      <SearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} onPick={openChat} recent={chats}
        projects={projects} />
      <ProjectDialog open={projectDialog.open} project={projectDialog.project}
        onClose={() => setProjectDialog({ open: false, project: null })} onSave={saveProject}
        onDelete={projectDialog.project ? () => setDeletingProject(projectDialog.project) : undefined} />
      <PromptDialog open={!!renaming} title="Rename chat" label="Title" initial={renaming?.topic || ''}
        confirm="Rename" onClose={() => setRenaming(null)}
        onSubmit={(topic) => {
          const c = renaming!;
          setRenaming(null);
          api.patch(`/chats/${c.sessionId}`, { topic }).then(refreshChats).catch((err) => fail(err));
        }} />
      <MoveMenu anchor={moving?.anchor || null} chat={moving?.chat || null} projects={projects}
        onClose={() => setMoving(null)}
        onMove={(projectId) => {
          const c = moving!.chat;
          setMoving(null);
          api.patch(`/chats/${c.sessionId}`, { projectId }).then(() => {
            refreshChats();
            if (c.sessionId === activeChatId) setActiveProjectId(projectId || null);
          }).catch((err) => fail(err));
        }} />
      <ChatMenu menu={chatMenu} onClose={() => setChatMenu(null)} actions={chatActions} />
      <ConfirmDialog open={!!deleting} title="Delete chat?" confirm="Delete"
        text={`"${deleting?.topic || 'This chat'}" and its messages will be deleted. Permanent memories stay.`}
        onClose={() => setDeleting(null)}
        onConfirm={() => {
          const c = deleting!;
          setDeleting(null);
          api.delete(`/chats/${c.sessionId}`).then(() => {
            refreshChats();
            if (c.sessionId === activeChatId) newChat(c.projectId);
          }).catch((err) => fail(err));
        }} />
      <ConfirmDialog open={!!deletingProject} title="Delete project?" confirm="Delete project"
        text={`"${deletingProject?.name}" will be deleted. Its chats are kept and move to your chat list.`}
        onClose={() => setDeletingProject(null)} onConfirm={() => removeProject(deletingProject!)} />

      <AccessKeyDialog open={gate === 'key'} onSubmit={(key) => { setAccessKey(key); checkAccess(); }} />
      {toast && (
        <Snackbar open autoHideDuration={5000} onClose={() => setToast(null)}
          anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}>
          <Alert severity={toast.severity} onClose={() => setToast(null)} variant="filled">{toast.text}</Alert>
        </Snackbar>
      )}
    </Box>
  );
}
