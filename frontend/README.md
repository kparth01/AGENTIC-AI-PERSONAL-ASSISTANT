# Assistant web UI

Jarvis web app v6 (React + Vite + MUI), in Parth's blue theme. It has a floating sidebar with projects, chats, search, memory and settings, a per-chat model picker, file attachments, tool switches and dictation. Replies stream with sources and token usage.

- `VITE_API_URL` sets the backend URL at build time (default `http://localhost:8000`).
- If the API has `APP_ACCESS_KEY` set, the UI asks for it once and keeps it in `localStorage`.
- `npm install && npm run dev` serves it on :5173. The `Dockerfile` builds it and serves it with nginx on `$PORT` (Railway).
