import { useState, MouseEvent, ReactNode } from 'react';
import Box from '@mui/material/Box';
import IconButton from '@mui/material/IconButton';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import ListItemIcon from '@mui/material/ListItemIcon';
import Divider from '@mui/material/Divider';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import CreateNewFolderOutlinedIcon from '@mui/icons-material/CreateNewFolderOutlined';
import SearchIcon from '@mui/icons-material/Search';
import PsychologyOutlinedIcon from '@mui/icons-material/PsychologyOutlined';
import DescriptionOutlinedIcon from '@mui/icons-material/DescriptionOutlined';
import ScheduleOutlinedIcon from '@mui/icons-material/ScheduleOutlined';
import SettingsOutlinedIcon from '@mui/icons-material/SettingsOutlined';
import FolderOutlinedIcon from '@mui/icons-material/FolderOutlined';
import MoreHorizIcon from '@mui/icons-material/MoreHoriz';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutlined';
import DriveFileMoveOutlinedIcon from '@mui/icons-material/DriveFileMoveOutlined';
import ViewSidebarOutlinedIcon from '@mui/icons-material/ViewSidebarOutlined';
import TelegramIcon from '@mui/icons-material/Telegram';
import Logo from './layouts/Logo';
import { BRAND } from '../theme';
import type { ChatSummary, Project } from '../types/models';

const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);
export const MOD = IS_MAC ? '⌘' : 'Ctrl+';
const SHIFT = IS_MAC ? '⇧' : 'Shift+';

export interface ChatActions {
  onRename: (chat: ChatSummary) => void
  onMove: (chat: ChatSummary, anchor: HTMLElement) => void
  onDelete: (chat: ChatSummary) => void
}

interface Props {
  collapsed: boolean
  onToggle?: () => void
  projects: Project[]
  chats: ChatSummary[]
  activeChatId: string | null
  activeProjectId: string | null
  view: string
  onNewChat: () => void
  onNewProject: () => void
  onSearch: () => void
  onMemory: () => void
  onDocuments: () => void
  onSchedules: () => void
  onSettings: () => void
  onSelectChat: (id: string) => void
  onSelectProject: (id: string) => void
  chatActions: ChatActions
}

function NavItem({ icon, label, shortcut, onClick, collapsed, active }: {
  icon: ReactNode, label: string, shortcut?: string, onClick: () => void, collapsed: boolean, active?: boolean,
}) {
  const body = (
    <Box component="button" onClick={onClick} sx={{
      all: 'unset', boxSizing: 'border-box', cursor: 'pointer', width: '100%', display: 'flex', alignItems: 'center',
      gap: 1.25, px: collapsed ? 0 : 1.25, py: 0.75, borderRadius: '10px', color: '#1e293b', fontSize: 14,
      justifyContent: collapsed ? 'center' : 'flex-start',
      bgcolor: active ? BRAND.sidebarActive : 'transparent',
      '&:hover': { bgcolor: active ? BRAND.sidebarActive : BRAND.sidebarHover },
      '&:focus-visible': { outline: `2px solid ${BRAND.blue}` },
      '& svg': { fontSize: 19, color: '#334155' },
    }}>
      {icon}
      {!collapsed && <Box sx={{ flex: 1, minWidth: 0 }}>{label}</Box>}
      {!collapsed && shortcut && (
        <Typography component="span" sx={{ fontSize: 11.5, color: '#94a3b8', letterSpacing: '.04em' }}>
          {shortcut}
        </Typography>
      )}
    </Box>
  );
  return collapsed ? <Tooltip title={label} placement="right">{body}</Tooltip> : body;
}

function Section({ title, children }: { title: string, children: ReactNode }) {
  return (
    <Box sx={{ mt: 2 }}>
      <Typography sx={{ px: 1.25, mb: 0.5, fontSize: 12.5, fontWeight: 500, color: '#64748b' }}>
        {title}
      </Typography>
      {children}
    </Box>
  );
}

function Row({ label, icon, active, onClick, onMore, secondary }: {
  label: string, icon?: ReactNode, active: boolean, onClick: () => void,
  onMore?: (e: MouseEvent<HTMLElement>) => void, secondary?: ReactNode,
}) {
  return (
    <Box onClick={onClick} role="button" tabIndex={0}
      onKeyDown={(e) => { if (e.key === 'Enter') onClick(); }}
      sx={{
        display: 'flex', alignItems: 'center', gap: 1.25, pl: 1.25, pr: 0.5, py: 0.55, borderRadius: '10px',
        cursor: 'pointer', fontSize: 14, color: '#1e293b', minHeight: 34,
        bgcolor: active ? BRAND.sidebarActive : 'transparent',
        '&:hover': { bgcolor: active ? BRAND.sidebarActive : BRAND.sidebarHover },
        '&:hover .more, & .more:focus-visible': { opacity: 1 },
        '&:focus-visible': { outline: `2px solid ${BRAND.blue}` },
        '& > svg': { fontSize: 19, color: '#334155' },
      }}>
      {icon}
      <Box sx={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {label}
      </Box>
      {secondary}
      {onMore && (
        <IconButton className="more" size="small" aria-label={`More options for ${label}`}
          onClick={(e) => { e.stopPropagation(); onMore(e); }}
          sx={{ opacity: { xs: 1, md: active ? 1 : 0 }, p: 0.4 }}>
          <MoreHorizIcon sx={{ fontSize: 18 }} />
        </IconButton>
      )}
    </Box>
  );
}

export default function Sidebar(props: Props) {
  const { collapsed, projects, chats, activeChatId, activeProjectId, view, chatActions } = props;
  const [menu, setMenu] = useState<{ anchor: HTMLElement, chat: ChatSummary } | null>(null);
  const looseChats = chats.filter((c) => !c.projectId);
  const floating = !!props.onToggle;

  return (
    <Box sx={{ height: '100%', p: floating ? 1 : 0, flexShrink: 0 }}>
    <Box sx={{
      height: '100%', display: 'flex', flexDirection: 'column', background: BRAND.sidebarGradient,
      borderRadius: floating ? '18px' : 0, boxShadow: floating ? '0 1px 2px rgba(15,23,42,0.06), 0 8px 24px rgba(25,118,210,0.08)' : 'none',
      width: collapsed ? 64 : 264, transition: 'width .2s ease', overflow: 'hidden',
    }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: collapsed ? 'center' : 'space-between',
        px: collapsed ? 0 : 1.75, pt: 'calc(env(safe-area-inset-top) + 14px)', pb: 1.25 }}>
        {!collapsed && <Logo />}
        {props.onToggle && (
          <Tooltip title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} placement="right">
            <IconButton onClick={props.onToggle} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              size="small" sx={{ color: '#475569' }}>
              <ViewSidebarOutlinedIcon sx={{ transform: 'scaleX(-1)' }} />
            </IconButton>
          </Tooltip>
        )}
      </Box>

      <Box sx={{ px: collapsed ? 1 : 1.25, display: 'flex', flexDirection: 'column', gap: 0.25 }}>
        <NavItem collapsed={collapsed} icon={<EditOutlinedIcon />} label="New chat" shortcut={floating ? `${MOD}${SHIFT}O` : undefined}
          onClick={props.onNewChat} active={view === 'chat' && !activeChatId && !activeProjectId} />
        <NavItem collapsed={collapsed} icon={<CreateNewFolderOutlinedIcon />} label="New project"
          shortcut={floating ? `${MOD}${SHIFT}E` : undefined} onClick={props.onNewProject} />
        <NavItem collapsed={collapsed} icon={<SearchIcon />} label="Search chats" shortcut={floating ? `${MOD}K` : undefined}
          onClick={props.onSearch} />
        <NavItem collapsed={collapsed} icon={<PsychologyOutlinedIcon />} label="Memory" onClick={props.onMemory}
          active={view === 'memory'} />
        <NavItem collapsed={collapsed} icon={<DescriptionOutlinedIcon />} label="Documents" onClick={props.onDocuments}
          active={view === 'documents'} />
        <NavItem collapsed={collapsed} icon={<ScheduleOutlinedIcon />} label="Scheduled" onClick={props.onSchedules}
          active={view === 'schedules'} />
        <NavItem collapsed={collapsed} icon={<SettingsOutlinedIcon />} label="Settings"
          onClick={props.onSettings} active={view === 'settings'} />
      </Box>

      {!collapsed && (
        <Box sx={{ flex: 1, overflowY: 'auto', px: 1.25, pb: 2, mt: 1 }}>
          <Section title="Projects">
            {projects.length === 0 && (
              <Typography sx={{ px: 1.25, py: 0.5, fontSize: 13, color: 'text.secondary' }}>
                Group related chats with shared instructions.
              </Typography>
            )}
            {projects.map((p) => (
              <Row key={p.projectId} label={p.name} icon={<FolderOutlinedIcon />}
                active={view === 'project' && activeProjectId === p.projectId}
                onClick={() => props.onSelectProject(p.projectId)} />
            ))}
          </Section>
          <Section title="Chats">
            {looseChats.length === 0 && (
              <Typography sx={{ px: 1.25, py: 0.5, fontSize: 13, color: 'text.secondary' }}>No chats yet.</Typography>
            )}
            {looseChats.map((c) => (
              <Row key={c.sessionId} label={c.topic || 'New chat'} active={c.sessionId === activeChatId}
                onClick={() => props.onSelectChat(c.sessionId)}
                secondary={c.channel === 'telegram'
                  ? <Tooltip title="Telegram chat"><TelegramIcon sx={{ fontSize: 16, color: '#229ED9' }} /></Tooltip>
                  : null}
                onMore={(e) => setMenu({ anchor: e.currentTarget, chat: c })} />
            ))}
          </Section>
        </Box>
      )}
      {collapsed && <Box sx={{ flex: 1 }} />}

      <ChatMenu menu={menu} onClose={() => setMenu(null)} actions={chatActions} />
    </Box>
    </Box>
  );
}

export function ChatMenu({ menu, onClose, actions }: {
  menu: { anchor: HTMLElement, chat: ChatSummary } | null, onClose: () => void, actions: ChatActions,
}) {
  return (
    <Menu anchorEl={menu?.anchor} open={!!menu} onClose={onClose}
      slotProps={{ paper: { sx: { borderRadius: 2, minWidth: 190 } } }}>
      <MenuItem onClick={() => { if (menu) actions.onRename(menu.chat); onClose(); }}>
        <ListItemIcon><EditOutlinedIcon fontSize="small" /></ListItemIcon>Rename
      </MenuItem>
      <MenuItem onClick={() => { if (menu) actions.onMove(menu.chat, menu.anchor); onClose(); }}>
        <ListItemIcon><DriveFileMoveOutlinedIcon fontSize="small" /></ListItemIcon>Move to project
      </MenuItem>
      <Divider />
      <MenuItem onClick={() => { if (menu) actions.onDelete(menu.chat); onClose(); }} sx={{ color: 'error.main' }}>
        <ListItemIcon><DeleteOutlineIcon fontSize="small" color="error" /></ListItemIcon>Delete
      </MenuItem>
    </Menu>
  );
}
