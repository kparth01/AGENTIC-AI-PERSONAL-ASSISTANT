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
