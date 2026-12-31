import axios from 'axios';
import type { Attachment, GeneratedFile, Source, Usage } from './types/models';

// Backend URL: set VITE_API_URL at build time (Railway passes it as a build variable).
export const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '');

const KEY_STORAGE = 'assistant-access-key';

export const getAccessKey = () => localStorage.getItem(KEY_STORAGE) || '';
export const setAccessKey = (key: string) => localStorage.setItem(KEY_STORAGE, key);
export const clearAccessKey = () => localStorage.removeItem(KEY_STORAGE);

const api = axios.create({ baseURL: API_URL, timeout: 300_000 });

api.interceptors.request.use((config) => {
  const key = getAccessKey();
  if (key) config.headers['X-Access-Key'] = key;
  return config;
});

export default api;

export const errorText = (err: any, fallback = 'Something went wrong.') =>
  err?.response?.data?.detail || err?.message || fallback;

export type StreamEvent =
  | { type: 'session', sessionId: string }
  | { type: 'status', text: string, tool?: string }
  | { type: 'text', delta: string }
  | { type: 'reset' }
  | { type: 'done', reply: string, topic: string, sessionId: string, images: string[], sources: Source[],
      files?: GeneratedFile[], usage: Usage, failed?: boolean };

export interface StreamBody {
  content: string
  sessionId?: string | null
  projectId?: string | null
  model?: string | null
  attachments?: string[]
  disabledTools?: string[]
}

// POST /chat/stream and call onEvent for each server-sent event as it arrives.
export async function streamChat(body: StreamBody, onEvent: (e: StreamEvent) => void,
                                 signal?: AbortSignal): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const key = getAccessKey();
  if (key) headers['X-Access-Key'] = key;
  const res = await fetch(`${API_URL}/chat/stream`, { method: 'POST', headers, body: JSON.stringify(body), signal });
  if (!res.ok || !res.body) {
    const err: any = new Error(`HTTP ${res.status}`);
    err.status = res.status;
    try { err.detail = (await res.json()).detail; } catch { /* not JSON */ }
    throw err;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const data = frame.split('\n').filter((l) => l.startsWith('data: ')).map((l) => l.slice(6)).join('\n');
      if (data) onEvent(JSON.parse(data));
    }
  }
}

const readAsDataUrl = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result));
  reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(file);
});

// Download a file the assistant made (needs the access key header, so fetch it rather than link to it).
export async function downloadFile(file: GeneratedFile): Promise<void> {
  const res = await api.get(`/files/${file.id}`, { responseType: 'blob' });
  const url = URL.createObjectURL(res.data);
  const a = document.createElement('a');
  a.href = url;
  a.download = file.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export async function uploadFile(file: File): Promise<Attachment> {
  const data = await readAsDataUrl(file);
  const res = await api.post('/attachments', { name: file.name, mime: file.type, data });
  return res.data;
}
