export type Role = 'user' | 'assistant' | 'system'

export interface AttachmentRef {
  id: string
  name: string
  kind: 'text' | 'image'
}

export interface Message {
  role: Role
  content: string
  timestamp?: number
  images?: string[]
  sources?: Source[]
  files?: GeneratedFile[]
  usage?: Usage
  model?: string
  attachments?: AttachmentRef[]
  failed?: boolean
}

export interface Source {
  kind: 'web' | 'pdf' | 'browser' | 'search' | 'doc'
  url: string
  title: string
  tokens?: number
}

export interface Usage {
  model_calls: number
  input_tokens: number
  output_tokens: number
  cache_read_tokens: number
  cache_write_tokens: number
  web_searches: number
  search_result_tokens: number
  pages_read: number
  page_tokens: number
  total_tokens: number
}

export interface ChatSummary {
  sessionId: string
  topic: string | null
  channel: string
  projectId: string | null
  model: string | null
  updatedAt: string | null
  snippet?: string
}

export interface ChatDetail extends ChatSummary {
  messages: Message[]
}

export interface Project {
  projectId: string
  name: string
  instructions: string
  createdAt: string | null
}

export interface ModelInfo {
  id: string
  contextWindow: number
  vision: boolean
}

export interface AppSettings {
  owner_name: string
  custom_instructions: string
  default_model: string
}

export interface Attachment {
  id: string
  name: string
  kind: 'text' | 'image'
  mime: string
  size: number
  chars: number
  documentId?: string
  indexError?: string
}

export interface GeneratedFile {
  id: string
  name: string
  mime: string
  size: number
}

export interface ScheduledTask {
  scheduleId: string
  title: string
  prompt: string
  cron: string
  when: string
  timezone: string
  enabled: boolean
  deliverTo: string
  sessionId: string
  nextRunAt: string | null
  nextRunLocal: string
  once: boolean
  lastRunAt: string | null
  lastStatus: string
}

export interface IndexedDocument {
  documentId: string
  name: string
  chunks: number
  chars: number
  createdAt: string | null
  expiresAt: string | null
}

export interface Memory {
  id: number
  content: string
  category: string
  importance: number
}
