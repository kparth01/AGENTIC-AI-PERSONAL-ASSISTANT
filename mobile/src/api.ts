// Talks to the same assistant-api as the web app, with the same X-Access-Key header.
import * as SecureStore from 'expo-secure-store';
import { fetch as streamingFetch } from 'expo/fetch';
import { File, Paths } from 'expo-file-system';
import type { Attachment, GeneratedFile, Source, Usage } from './types';

export const DEFAULT_API_URL = 'https://assistant-api-production-4ab695c1.up.railway.app';
const KEY = 'assistant-access-key';
const URL_KEY = 'assistant-api-url';

let apiUrl = DEFAULT_API_URL;
let accessKey = '';

export async function loadCredentials(): Promise<boolean> {
  accessKey = (await SecureStore.getItemAsync(KEY)) || '';
  apiUrl = (await SecureStore.getItemAsync(URL_KEY)) || DEFAULT_API_URL;
  return Boolean(accessKey);
}

export async function saveCredentials(url: string, key: string): Promise<void> {
  apiUrl = url.trim().replace(/\/$/, '') || DEFAULT_API_URL;
  accessKey = key.trim();
  await SecureStore.setItemAsync(KEY, accessKey);
  await SecureStore.setItemAsync(URL_KEY, apiUrl);
}

export async function clearCredentials(): Promise<void> {
  accessKey = '';
  await SecureStore.deleteItemAsync(KEY);
}

export const getApiUrl = () => apiUrl;

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

const headers = (json = true): Record<string, string> => ({
  ...(json ? { 'Content-Type': 'application/json' } : {}),
  'X-Access-Key': accessKey,
});

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${apiUrl}${path}`, { method, headers: headers(), body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError("Can't reach the assistant. Check your connection.", 0);
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    if (res.status === 401) detail = 'The access key is wrong or missing.';
    throw new ApiError(detail, res.status);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const errorText = (err: unknown, fallback = 'Something went wrong.') =>
  err instanceof Error && err.message ? err.message : fallback;

export type StreamEvent =
  | { type: 'session'; sessionId: string }
  | { type: 'status'; text: string; tool?: string }
  | { type: 'text'; delta: string }
  | { type: 'reset' }
  | { type: 'done'; reply: string; topic: string; sessionId: string; sources: Source[]; files?: GeneratedFile[];
      usage: Usage; failed?: boolean };

// POST /chat/stream and call onEvent for each server-sent event as it arrives (expo/fetch streams the body).
export async function streamChat(body: { content: string; sessionId?: string | null; attachments?: string[] },
                                 onEvent: (e: StreamEvent) => void, signal?: AbortSignal): Promise<void> {
  const res = await streamingFetch(`${apiUrl}/chat/stream`, { method: 'POST', headers: headers(), body: JSON.stringify(body), signal });
  if (!res.ok || !res.body) {
    let detail = `HTTP ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    throw new ApiError(res.status === 401 ? 'The access key is wrong or missing.' : detail, res.status);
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

// Upload a picked file (read as base64) to POST /attachments; text and PDFs are indexed for 90 days.
export async function uploadFile(uri: string, name: string, mime: string): Promise<Attachment> {
  const data = await new File(uri).base64();
  return api<Attachment>('POST', '/attachments', { name, mime, data });
}

// Download a generated file (e.g. a zip) to the cache with the access key; returns its local URI.
export async function downloadFile(file: GeneratedFile): Promise<string> {
  const target = new File(Paths.cache, file.name.replace(/[^A-Za-z0-9._-]/g, '_'));
  const saved = await File.downloadFileAsync(`${apiUrl}/files/${file.id}`, target,
                                             { headers: { 'X-Access-Key': accessKey }, idempotent: true });
  return saved.uri;
}
