import axios from 'axios';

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

export type StreamEvent =
  | { type: 'status', text: string, tool?: string }
  | { type: 'text', delta: string }
  | { type: 'reset' }
  | { type: 'done', reply: string, topic: string, images: string[], sources: any[], usage: any, failed?: boolean };

// POST /chat/stream and call onEvent for each server-sent event as it arrives.
export async function streamChat(body: object, onEvent: (e: StreamEvent) => void): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const key = getAccessKey();
  if (key) headers['X-Access-Key'] = key;
  const res = await fetch(`${API_URL}/chat/stream`, { method: 'POST', headers, body: JSON.stringify(body) });
  if (!res.ok || !res.body) {
    const err: any = new Error(`HTTP ${res.status}`);
    err.status = res.status;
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
