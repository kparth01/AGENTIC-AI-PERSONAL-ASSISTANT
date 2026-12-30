# Assistant web UI

The JARVIS simple front end (React + Vite + MUI), pointed at the assistant API.

- `VITE_API_URL` sets the backend URL at build time (default `http://localhost:8000`).
- If the API has `APP_ACCESS_KEY` set, the UI asks for it once and keeps it in `localStorage`.
- `npm install && npm run dev` serves it on :5173. The `Dockerfile` builds it and serves it with nginx on `$PORT` (Railway).
