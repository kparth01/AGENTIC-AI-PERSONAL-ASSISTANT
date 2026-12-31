export type Role = 'user' | 'assistant' | 'system';

export interface Source { kind: 'web' | 'pdf' | 'browser' | 'search' | 'doc'; url: string; title: string; tokens?: number }
export interface GeneratedFile { id: string; name: string; mime: string; size: number }
export interface Usage {
  model_calls: number; input_tokens: number; output_tokens: number; cache_read_tokens: number;
  web_searches: number; search_result_tokens: number; pages_read: number; page_tokens: number;
}
export interface AttachmentRef { id: string; name: string; kind: 'text' | 'image' }
export interface Message {
  role: Role; content: string; sources?: Source[]; files?: GeneratedFile[]; usage?: Usage;
  attachments?: AttachmentRef[]; failed?: boolean; images?: string[];
}
export interface ChatSummary { sessionId: string; topic: string | null; channel: string; updatedAt: string | null }
export interface Attachment { id: string; name: string; kind: 'text' | 'image'; size: number; documentId?: string; indexError?: string }
export interface IndexedDocument { documentId: string; name: string; chunks: number; createdAt: string | null; expiresAt: string | null }
export interface ScheduledTask {
  scheduleId: string; title: string; when: string; timezone: string; enabled: boolean; once: boolean;
  deliverTo: string; sessionId: string; nextRunLocal: string; lastRunAt: string | null; lastStatus: string;
}
